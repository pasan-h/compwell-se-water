"""CompWell Web Forms client. Keep credentials and form state in memory only."""

import asyncio
import logging
from datetime import date
import re
from time import monotonic
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup

BASE = "https://compwell.se/anvandare/"
_LOGGER = logging.getLogger(__name__)
PAGES = {"water": "Usr_water.aspx", "temperature": "Usr_comfort.aspx"}
MONTHS = "jan feb mar apr maj jun jul aug sep okt nov dec".split()


class PortalError(Exception):
    """Unexpected page or temporary failure."""


class LoginError(PortalError):
    """Invalid property or credentials."""


class Throttled(PortalError):
    """Stop the entire refresh."""

    def __init__(self, seconds):
        self.seconds = seconds


def number(text):
    text = text.strip().replace("\xa0", "").replace(" ", "").replace(",", ".")
    if text in ("", "-", "–"):
        return None
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        raise PortalError("Unexpected number")
    return float(text)


def grid(page, suffix):
    table = page.find("table", id=re.compile("_" + suffix + "$"))
    if table is None:
        return []
    return [
        [c.get_text(strip=True) for c in r.find_all(["td", "th"], recursive=False)]
        for r in table.find_all("tr")
    ]


def daily(page, kind, month):
    rows = grid(page, "GridViewTempConsumption")
    if not rows:
        if page.select_one('select[name$="DropDownListConsumptionType"]'):
            return {}
        raise PortalError("Missing daily report")
    expected = ["Kallvatten", "Varmvatten"] if kind == "water" else ["Rum 1"]
    headers = [c for c in rows[0] if c]
    if len(headers) < len(expected) or not all(
        headers[i].startswith(label) for i, label in enumerate(expected)
    ):
        raise PortalError("Unexpected columns")
    result = {}
    for row in rows[1:]:
        if not row or not row[0] or row[0] == "Summa":
            continue
        day = date.fromisoformat(row[0])
        if day.replace(day=1) != month or day.isoformat() in result:
            raise PortalError("Unexpected date")
        values = [number(v) for v in row[1 : 1 + len(expected)]]
        if len(values) != len(expected) or None in values:
            continue
        if kind == "water" and any(v < 0 or not v.is_integer() for v in values):
            raise PortalError("Unexpected litre reading")
        result[day.isoformat()] = values
    return result


def monthly(page):
    dates, cold, hot, temp = [
        grid(page, "GridViewConsumption" + key) for key in ("Date", "CW", "WW", "TEMP")
    ]
    if not dates or not all(len(rows) >= len(dates) - 1 for rows in (cold, hot, temp)):
        raise PortalError("Incomplete monthly report")
    rates = []
    for key in ("CW", "WW"):
        field = page.find("input", id=re.compile("TextBoxPriser" + key + "$"))
        rates.append(number(field["value"]) if field else None)
    history = {}
    count = len(dates) - 1
    for d, c, h, t in zip(
        dates[1:], cold[-count:], hot[-count:], temp[-count:], strict=True
    ):
        year, label = d[0].lower().split("-")
        label = label.rstrip(".")[:3]
        label = {"may": "maj", "oct": "okt"}.get(label, label)
        month = date(int(year), MONTHS.index(label) + 1, 1)
        history[month.isoformat()] = [number(x) for x in (c[0], h[0], c[1], h[1], t[0])]
    if not history:
        raise PortalError("No monthly rows")
    return rates, history


def fields(page):
    return {
        i["name"]: i.get("value", "") for i in page.select('input[type="hidden"][name]')
    }


def previous_form(page):
    menu = page.select_one('select[name$="DropDownListConsumptionType"]')
    if not menu:
        raise PortalError("Missing report selector")
    option = next(
        (
            o
            for o in menu.find_all("option")
            if o.get_text(strip=True) == "Föreg. månad"
        ),
        None,
    )
    if not option:
        raise PortalError("Missing previous month")
    return {
        **fields(page),
        "__EVENTTARGET": menu["name"],
        "__EVENTARGUMENT": "",
        menu["name"]: option.get("value", option.get_text(strip=True)),
    }


class Client:
    def __init__(self, session, credentials):
        self.session = session
        self.credentials = credentials
        self.signed_in = False
        self.next_request = 0

    async def request(self, url, data=None):
        for _ in range(4):
            if not url.startswith(BASE):
                raise PortalError("Unexpected destination")
            await asyncio.sleep(max(0, self.next_request - monotonic()))
            self.next_request = monotonic() + 2
            async with self.session.request(
                "POST" if data else "GET",
                url,
                data=data,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=25),
            ) as response:
                if response.status in (301, 302, 303):
                    url = urljoin(url, response.headers["Location"])
                    data = None
                    continue
                if response.status in (403, 429, 503):
                    delay = response.headers.get("Retry-After", "")
                    raise Throttled(max(86400, int(delay) if delay.isdigit() else 0))
                if response.status != 200:
                    raise PortalError("Report unavailable")
                html = await response.text(encoding=response.charset or "utf-8")
            return url, await asyncio.to_thread(BeautifulSoup, html, "html.parser")
        raise PortalError("Too many redirects")

    async def submit(self, url, page, data):
        return await self.request(urljoin(url, page.form.get("action") or url), data)

    async def login(self, start=None):
        self.signed_in = False
        url, page = start or await self.request(BASE)
        button = page.find("input", attrs={"name": re.compile(r"\$StartNextButton$")})
        if not button or not page.select_one('input[name="Wizard1$TextBoxClient"]'):
            raise PortalError("Unknown property form")
        url, page = await self.submit(
            url,
            page,
            {
                **fields(page),
                "Wizard1$TextBoxClient": self.credentials["property"],
                button["name"]: button.get("value", "Nästa"),
            },
        )
        if page.select_one('input[name="Wizard1$TextBoxClient"]'):
            raise LoginError()
        for key in ("TextBoxLogin", "TextBoxPassword", "FinishButton"):
            if not page.find("input", attrs={"name": "Wizard1$" + key}):
                raise PortalError("Unknown sign-in form")
        url, page = await self.submit(
            url,
            page,
            {
                **fields(page),
                "Wizard1$TextBoxLogin": self.credentials["username"],
                "Wizard1$TextBoxPassword": self.credentials["password"],
                "Wizard1$FinishButton.x": "5",
                "Wizard1$FinishButton.y": "5",
            },
        )
        if page.select_one('input[name^="Wizard1$"]'):
            raise LoginError()
        if (
            not page.select_one('a[href*="Usr_water.aspx" i]')
            and "usr_start.aspx" not in url.lower()
        ):
            raise PortalError("Unrecognized sign-in response")
        self.signed_in = True

    async def report(self, path):
        url, page = await self.request(BASE + path)
        if page.select_one('input[name^="Wizard1$"]'):
            if self.logged_in_this_run:
                raise LoginError()
            await self.login((url, page))
            self.logged_in_this_run = True
            url, page = await self.request(BASE + path)
        return url, page

    async def collect(self, today, cache):
        month = today.replace(day=1)
        previous = date.fromordinal(month.toordinal() - 1).replace(day=1)
        self.logged_in_this_run = False
        if not self.signed_in:
            await self.login()
            self.logged_in_this_run = True
        rollover = cache.get("month") != month.isoformat()
        for kind, path in PAGES.items():
            url, page = await self.report(path)
            readings = cache.setdefault(kind, {})
            current = daily(page, kind, month)
            readings.update(current)
            if rollover:
                _, old = await self.submit(url, page, previous_form(page))
                prior = daily(old, kind, previous)
                readings.update(prior)
        cache["month"] = month.isoformat()
        if cache.get(
            "rates_month"
        ) != month.isoformat() and today.toordinal() >= cache.get("rates_retry", 0):
            _, page = await self.report("Usr_monthly_consumption.aspx")
            try:
                rates, history = monthly(page)
            except (PortalError, ValueError, IndexError, KeyError):
                _LOGGER.warning("Monthly summary unavailable, retaining daily readings")
                cache["rates_retry"] = today.toordinal() + 7
                cache.pop("rates", None)
            else:
                cache["rates"] = rates
                cache.setdefault("history", {}).update(history)
                cache["rates_month"] = month.isoformat()
        return cache
