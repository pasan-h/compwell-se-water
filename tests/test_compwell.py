"""Offline regression tests with synthetic forms. No network or apartment credentials."""

import asyncio
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import patch, AsyncMock

from bs4 import BeautifulSoup
from custom_components.compwell import data, portal

ROOT = Path(__file__).resolve().parents[1]


def form(body):
    return (
        '<form action=""><input type="hidden" name="__VIEWSTATE" value="stub">'
        + body
        + "</form>"
    )


FIRST = form(
    '<input name="Wizard1$TextBoxClient"><input type="submit" name="Wizard1$StartNavigationTemplateContainerID$StartNextButton" value="Nästa">'
)
SECOND = form(
    '<input name="Wizard1$TextBoxLogin"><input name="Wizard1$TextBoxPassword" type="password"><input type="submit" name="Wizard1$FinishPreviousButton"><input type="image" name="Wizard1$FinishButton">'
)
HOME = '<a href="Usr_water.aspx">Vatten</a>'
MENU = '<select name="ctl00$ContentPlaceHolder1$DropDownListConsumptionType"><option value="d">Föreg. dygn</option><option value="m">Nuv. månad</option><option value="p">Föreg. månad</option></select>'


def table(key, rows):
    return (
        '<table id="ctl00_ContentPlaceHolder1_GridView'
        + key
        + '">'
        + "".join(
            "<tr>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>" for row in rows
        )
        + "</table>"
    )


def report(day, water):
    rows = (
        [
            ["", "Kallvatten (l)", "Varmvatten (l)"],
            [day, "101", "20"],
            ["Summa", "101", "20"],
        ]
        if water
        else [["", "Rum 1 (°C)", "Utomhus (°C)"], [day, "21,7", ""]]
    )
    return form(MENU + table("TempConsumption", rows))


HISTORY = (
    '<input id="a_TextBoxPriserCW" value="20"><input id="a_TextBoxPriserWW" value="60">'
    + table("ConsumptionDate", [["Månad"], ["2026-Jan"], ["2025-Dec"]])
    + table("ConsumptionCW", [["m³", "kr"], ["0.10", "2.00"], ["5.23", "104.60"]])
    + table("ConsumptionWW", [["m³", "kr"], ["0.02", "1.20"], ["2.40", "144.00"]])
    + table("ConsumptionTEMP", [["°C"], ["21.7"], ["22"]])
)


class Response:
    charset = "utf-8"

    def __init__(self, html, status=200, **headers):
        self.html, self.status, self.headers = html, status, headers

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self, **kwargs):
        return self.html


class Session:
    def __init__(self, *responses):
        self.pending = list(responses)
        self.calls = []

    def request(self, method, url, data, **kwargs):
        self.calls.append((method, url, data))
        response = self.pending.pop(0)
        return response if isinstance(response, Response) else Response(response)


def client(*responses):
    return portal.Client(
        Session(*responses), dict(property="test", username="test", password="stub")
    )


class TestPortal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mocked = patch.object(asyncio, "sleep", new_callable=AsyncMock)
        mocked.start()
        self.addCleanup(mocked.stop)

    async def test_initial_and_warm_requests(self):
        now = date(2026, 1, 2)
        reports = [report("2026-01-01", water) for water in (True, False)]
        c = client(
            FIRST,
            SECOND,
            HOME,
            reports[0],
            report("2025-12-31", True),
            reports[1],
            report("2025-12-31", False),
            HISTORY,
            *reports,
        )
        cache = await c.collect(now, {})
        calls = c.session.calls
        self.assertEqual(len(calls), 8)
        self.assertEqual(calls[1][2]["Wizard1$TextBoxClient"], "test")
        self.assertNotIn("Wizard1$FinishPreviousButton", calls[2][2])
        self.assertIn("Wizard1$FinishButton.x", calls[2][2])
        for i in [4, 6]:
            post = calls[i][2]
            self.assertEqual(post[post["__EVENTTARGET"]], "p")
            self.assertEqual(post["__VIEWSTATE"], "stub")
        after = await c.collect(now, cache)
        self.assertEqual(len(calls), 10)
        state = data.values(after, now)
        self.assertEqual(state["water_total"], 242)
        self.assertEqual(state["water_month"], 121)
        self.assertEqual(state["temperature"], 21.7)
        self.assertEqual(state["water_cost"], 3.2)
        self.assertNotIn("stub", json.dumps(cache))
        series = dict(data.series(cache, now))
        self.assertEqual(series["water"][-1]["sum"], 242)
        self.assertEqual(series["monthly_cold"][-1]["sum"], 5.23)
        self.assertEqual(series["monthly_temperature"][-1]["mean"], 22)
        self.assertEqual(
            series["monthly_temperature"][-1]["start"].date(), date(2025, 12, 31)
        )

    async def test_rejected_login_stops(self):
        c = client(FIRST, SECOND, SECOND)
        with self.assertRaises(portal.LoginError):
            await c.collect(date.today(), {})
        self.assertEqual(len(c.session.calls), 3)

    async def test_rollover_without_current_rows(self):
        c = client(
            form(MENU),
            report("2025-12-31", True),
            form(MENU),
            report("2025-12-31", False),
            HISTORY,
        )
        c.signed_in = True
        today = date(2026, 1, 1)
        cache = await c.collect(today, {"month": "2025-12-01"})
        self.assertEqual(len(c.session.calls), 5)
        state = data.values(cache, today)
        self.assertEqual(state["water_yesterday"], 121)
        self.assertEqual(state["temperature"], 21.7)
        self.assertIsNone(state["water_month"])

    async def test_invalid_prices_preserve_daily(self):
        pair = [report("2026-01-01", water) for water in (True, False)]
        c = client(*pair, "<html></html>", *pair)
        c.signed_in = True
        with self.assertLogs(portal.__name__):
            cache = await c.collect(date(2026, 1, 2), {"month": "2026-01-01"})
        self.assertEqual(data.values(cache, date(2026, 1, 2))["water_month"], 121)
        await c.collect(date(2026, 1, 3), cache)
        self.assertEqual(len(c.session.calls), 5)

    async def test_expired_session(self):
        c = client(
            FIRST, SECOND, HOME, report("2026-01-01", True), report("2026-01-01", False)
        )
        c.signed_in = True
        await c.collect(
            date(2026, 1, 2), {"month": "2026-01-01", "rates_month": "2026-01-01"}
        )
        self.assertEqual(len(c.session.calls), 5)

    async def test_no_external_redirect(self):
        c = client(Response("", 302, Location="https://example.org/"))
        with self.assertRaises(portal.PortalError):
            await c.login()
        self.assertEqual(len(c.session.calls), 1)

    async def test_rate_limit(self):
        c = client(Response("", 429, **{"Retry-After": "90000"}))
        with self.assertRaises(portal.Throttled) as err:
            await c.login()
        self.assertEqual(err.exception.seconds, 90000)
        self.assertEqual(len(c.session.calls), 1)

    def test_missing_and_zero(self):
        cache = {"water": {"2025-12-31": [0, 1]}, "temperature": {}}
        state = data.values(cache, date(2026, 1, 1))
        self.assertEqual(state["cold_yesterday"], 0)
        self.assertIsNone(state["cold_month"])
        self.assertIsNone(state["temperature"])
        self.assertIsNone(data.values(cache, date(2026, 1, 2))["water_yesterday"])

    def test_cost_rounding_and_dates(self):
        cache = {
            "water": {
                "2026-03-28": [4, 10],
                "2026-03-29": [4, 0],
                "2026-03-30": [900, 900],
            },
            "rates": [20, 60],
        }
        today = date(2026, 3, 30)
        stats = dict(data.series(cache, today))
        for key, sums in (("cold", [0, 0, 0.2]), ("hot", [0, 0.6, 0.6])):
            points = stats[key + "_cost"]
            self.assertEqual([p["sum"] for p in points], sums)
            self.assertEqual(
                [p["start"] for p in points], [p["start"] for p in stats[key]]
            )
            self.assertEqual(
                points[-1]["start"].timestamp() - points[-2]["start"].timestamp(),
                23 * 3600,
            )
        self.assertEqual(stats, dict(data.series(cache, today)))
        zero = dict(data.series({"water": {"2026-03-28": [0, 10]}}, today))
        self.assertEqual(zero["cold_cost"][-1]["sum"], 0)
        self.assertNotIn("hot_cost", zero)

    def test_monthly_allocation_and_gaps(self):
        cache = {
            "water": {f"2026-02-{d:02}": [101, 20] for d in range(1, 29)},
            "history": {"2026-02-01": [2.83, 0.56, 50.01, 30, 22]},
            "rates_month": "2026-03-01",
            "rates": [99, 99],
        }
        today = date(2026, 3, 2)
        stats = dict(data.series(cache, today))
        self.assertEqual(stats["cold_cost"][-1]["sum"], 50.01)
        self.assertEqual(stats["hot_cost"][-1]["sum"], 30)
        self.assertEqual(stats["cold_cost"][14]["sum"], 25.01)
        cache["water"]["2026-02-28"][0] += 100
        self.assertNotIn("cold_cost", dict(data.series(cache, today)))
        del cache["water"]["2026-02-28"]
        self.assertNotIn("hot_cost", dict(data.series(cache, today)))
        cache["monthly_rates"] = {"2026-02-01": [20, None]}
        self.assertEqual(dict(data.series(cache, today))["cold_cost"][-1]["sum"], 54.6)

    def test_monthly_fill(self):
        cache = {
            "water": {"2026-03-01": [100, 50], "2026-03-02": [100, 50]},
            "history": {
                "2026-01-01": [5.0, 3.0, 115.0, 210.0, 22],
                "2026-02-01": [1.0, None, 23.0, None, 22],
                "2026-03-01": [9, 9, 9, 9, 22],
                "2026-04-01": [9, 9, 9, 9, 22],
            },
            "monthly_rates": {"2026-03-01": [20, 60]},
            "rates_month": "2026-04-01",
        }
        today = date(2026, 4, 3)
        stats = dict(data.series(cache, today))
        for key, sums in (
            ("cold", [0, 5000, 6000, 6000, 6100, 6200]),
            ("hot", [0, 3000, 3000, 3050, 3100]),
            ("water", [0, 8000, 8000, 8150, 8300]),
            ("cold_cost", [0, 115, 138, 138, 140, 142]),
        ):
            self.assertEqual([p["sum"] for p in stats[key]], sums)
        self.assertEqual(stats["cold"][1]["start"].date(), date(2026, 1, 31))
        self.assertNotIn("temperature", stats)
        # A later gap month adds to the running sum.
        cache["water"] = {"2026-01-31": [10, 10], "2026-03-01": [5, 5]}
        cache["history"]["2026-01-01"] = [9, 9, 9, 9, 22]
        stats = dict(data.series(cache, today))
        self.assertEqual([p["sum"] for p in stats["cold"]], [0, 10, 1010, 1015])

    def test_wrong_month(self):
        with self.assertRaises(portal.PortalError):
            portal.daily(
                BeautifulSoup(report("2026-01-01", True), "html.parser"),
                "water",
                date(2025, 12, 1),
            )

    def test_packaging(self):
        folder = ROOT / "custom_components" / "compwell"
        for path in [ROOT / "hacs.json", *folder.rglob("*.json")]:
            json.loads(path.read_text(encoding="utf-8"))
        for path in folder.glob("*.py"):
            compile(path.read_bytes(), str(path), "exec")
        self.assertTrue((folder / "brand" / "icon.png").is_file())
