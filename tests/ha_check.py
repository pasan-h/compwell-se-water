"""Run in a disposable, network-disabled Home Assistant container."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
import sys
from unittest.mock import patch
import traceback

from homeassistant import bootstrap, core, loader
from homeassistant.components.energy import data as energy, validate
from homeassistant.components.recorder import get_instance, statistics
from homeassistant.components.recorder.tasks import StatisticsTask
from zeroconf import IPVersion

sys.path.insert(0, "/config/tests")
sys.path.insert(0, "/config")
import test_compwell as fixture  # noqa: E402


async def run():
    hass = core.HomeAssistant("/config")
    loader.async_setup(hass)
    hass.config.skip_pip = True
    config = {
        "homeassistant": {
            "time_zone": "Europe/Stockholm",
            "currency": "SEK",
            "latitude": 59.3,
            "longitude": 18.0,
            "elevation": 1,
            "unit_system": "metric",
        },
        "recorder": {"commit_interval": 0},
        "energy": {},
        "sensor": {},
        "frontend": {},
        "http": {},
    }
    assert await bootstrap.async_from_config_dict(config, hass)
    await hass.async_start()
    await hass.async_block_till_done()
    print(
        "Components:",
        set(hass.config.components) & {"energy", "recorder", "sensor", "frontend"},
    )
    assert {"energy", "recorder"} <= hass.config.components
    today = datetime.now(fixture.data.ZONE).date()
    month = today.replace(day=1)
    prev = month - timedelta(days=1)
    yesterday = today - timedelta(days=1)
    if yesterday < month:
        # A first-of-month test still needs a completed current-month day.
        today = prev
        month = today.replace(day=1)
        prev = month - timedelta(days=1)
        yesterday = today - timedelta(days=1)
    history = fixture.HISTORY.replace("2026-Jan", month.strftime("%Y-%b")).replace(
        "2025-Dec", prev.strftime("%Y-%b")
    )
    history = (
        history.replace("5.23", "0.10")
        .replace("104.60", "1.90")
        .replace("2.40", "0.02")
        .replace("144.00", "1.10")
    )
    prior = fixture.report(str(prev), True).replace(
        f"<tr><td>{prev}</td>",
        "".join(
            f"<tr><td>{prev.replace(day=d)}</td><td>0</td><td>0</td></tr>"
            for d in range(1, prev.day)
        )
        + f"<tr><td>{prev}</td>",
    )
    session = fixture.Session(
        fixture.FIRST,
        fixture.SECOND,
        fixture.HOME,
        fixture.report(str(yesterday), True),
        prior,
        fixture.report(str(yesterday), False),
        fixture.report(str(prev), False),
        history,
    )
    flow = hass.config_entries.flow
    result = await flow.async_init("compwell", context={"source": "user"})
    print("Flow:", result["type"], result.get("step_id"))
    result = await flow.async_configure(result["flow_id"], {"property": "fixture"})
    assert result["step_id"] == "credentials"
    import custom_components.compwell.coordinator as coordinator

    with (
        patch.object(coordinator, "async_create_clientsession", return_value=session),
        patch.object(coordinator, "datetime") as clock,
    ):
        clock.now.return_value = datetime.combine(
            today, datetime.min.time(), fixture.data.ZONE
        )
        # Simulate a v0.1 installation with no daily cost statistics.
        original = coordinator.series
        with patch.object(
            coordinator,
            "series",
            lambda *args: (
                (key, points)
                for key, points in original(*args)
                if key not in ("cold_cost", "hot_cost")
            ),
        ):
            result = await flow.async_configure(
                result["flow_id"], {"username": "fixture", "password": "fixture"}
            )
            await hass.async_block_till_done()
        entry = result["result"]
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        print("Entry:", entry.state, "fixture requests", len(session.calls))
        assert entry.state.value == "loaded"
        integration = await loader.async_get_integration(hass, "compwell")
        print("Loaded version:", integration.version)
        assert str(integration.version) == "0.2.0"
        states = [
            s for s in hass.states.async_all("sensor") if "compwell" in s.entity_id
        ]
        print("Sensor count:", len(states))
        assert len(states) == 17 and all(
            s.state not in ("unknown", "unavailable") for s in states
        )
        rec = get_instance(hass)
        await rec.async_block_till_done()
        now = datetime.now(timezone.utc)
        rec.queue_task(
            StatisticsTask(
                now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0), True
            )
        )
        await hass.async_add_executor_job(rec.block_till_done)
        await rec.async_block_till_done()
        manager = await energy.async_get_manager(hass)
        prefix = "compwell:" + entry.entry_id.lower() + "_"
        rows = await rec.async_add_executor_job(
            statistics.statistics_during_period,
            hass,
            datetime.now(timezone.utc) - timedelta(days=65),
            None,
            None,
            "hour",
            None,
            {"sum", "mean"},
        )
        print(
            "Imported:",
            {
                k.split("_", 1)[1]: len(v)
                for k, v in rows.items()
                if k.startswith(prefix)
            },
        )
        assert len([k for k in rows if k.startswith(prefix)]) == 11
        assert rows[prefix + "water"][-1]["sum"] == 242
        days = await rec.async_add_executor_job(
            statistics.statistics_during_period,
            hass,
            datetime.now(timezone.utc) - timedelta(days=65),
            None,
            {prefix + k for k in ("water", "cold", "hot", "cold_cost", "hot_cost")},
            "day",
            None,
            {"change"},
        )
        changes = [r["change"] for r in days[prefix + "water"]]
        print("Daily changes in L:", changes)
        for key, expected in (
            ("cold", [101, 101]),
            ("hot", [20, 20]),
            ("cold_cost", [1.90, 2]),
            ("hot_cost", [1.10, 1.20]),
        ):
            actual = [round(r["change"], 2) for r in days[prefix + key]]
            print(key, actual[-2:])
            assert actual == [0] * (prev.day - 1) + expected
            assert [r["start"] for r in days[prefix + key]] == [
                r["start"] for r in days[prefix + "water"]
            ]
        for keys, priced in [
            ([prefix + "water"], False),
            ([prefix + "cold", prefix + "hot"], False),
            (["sensor.compwell_water_total"], False),
            (
                ["sensor.compwell_cold_water_total", "sensor.compwell_hot_water_total"],
                True,
            ),
        ]:
            sources = [
                energy.WATER_SOURCE_SCHEMA(
                    {
                        "type": "water",
                        "stat_energy_from": k,
                        "stat_cost": k + "_cost"
                        if k in (prefix + "cold", prefix + "hot")
                        else None,
                        "entity_energy_price": k.removesuffix("_total") + "_price"
                        if priced
                        else None,
                    }
                )
                for k in keys
            ]
            await manager.async_update({"energy_sources": sources})
            await hass.async_block_till_done()
            await rec.async_block_till_done()
            issues = await validate.async_validate(hass)
            print("Energy", [k.replace(prefix, "history.") for k in keys], issues)
            assert not any(source.issues for source in issues.energy_sources)
        assert changes == [0] * (prev.day - 1) + [121, 121]
        # Feed a new day through the coordinator without contacting the portal.
        coord = entry.runtime_data
        coord.cache["water"][str(today)] = [100, 50]
        coord.async_set_updated_data(
            fixture.data.values(coord.cache, today + timedelta(days=1))
        )
        await hass.async_block_till_done()
        costs = hass.data["energy"]["cost_sensors"]
        amounts = [float(hass.states.get(costs[k]).state) for k in keys]
        print("Energy computed SEK for 100 L cold and 50 L hot:", amounts)
        assert [round(v, 2) for v in amounts] == [2.00, 3.00]
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert len(session.calls) == 8
        print("Reload:", entry.state)
        assert entry.state.value == "loaded"
    await hass.async_stop()


logging.basicConfig(level=logging.ERROR)
try:
    with patch(
        "homeassistant.components.zeroconf._async_get_zc_args",
        return_value={"interfaces": ["127.0.0.1"], "ip_version": IPVersion.V4Only},
    ):
        asyncio.run(asyncio.wait_for(run(), 85))
except BaseException:
    traceback.print_exc()
    sys.stdout.flush()
    os._exit(1)
print("DONE")
