"""Exercise the actual refresh method with in-memory HA dependencies."""

import sys
from datetime import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from custom_components.compwell.data import ZONE, scheduled_after

from custom_components.compwell.portal import LoginError, PortalError, Throttled


class AuthFailed(Exception):
    pass


class Failed(Exception):
    def __init__(self, message, retry_after):
        self.delay = retry_after


def coordinator_class():
    modules = {
        "homeassistant." + name: MagicMock()
        for name in (
            "components.recorder.models",
            "components.recorder.statistics",
            "exceptions",
            "helpers.aiohttp_client",
            "helpers.storage",
            "helpers.update_coordinator",
        )
    }
    modules["homeassistant.exceptions"].ConfigEntryAuthFailed = AuthFailed
    modules["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = object
    modules["homeassistant.helpers.update_coordinator"].UpdateFailed = Failed
    with patch.dict(sys.modules, modules):
        from custom_components.compwell.coordinator import CompWellCoordinator

        return CompWellCoordinator


class TestCoordinator(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cls = coordinator_class()
        self.c = object.__new__(cls)
        self.c.config_entry = SimpleNamespace(data={}, options={})
        self.c.store = AsyncMock()
        self.c.store.async_load.return_value = {}
        self.c.client = AsyncMock()
        self.c.cache = None
        self.c.publish_statistics = MagicMock()

    async def restart(self):
        self.c.store.async_load.return_value = self.c.store.async_save.call_args.args[0]
        self.c.cache = None
        return await self.c._async_update_data()

    async def test_throttle_persists(self):
        self.c.client.collect.side_effect = Throttled(90000)
        with self.assertRaises(Failed) as exc:
            await self.c._async_update_data()
        self.assertEqual(exc.exception.delay, 90000)
        with self.assertRaises(Failed):
            await self.restart()
        self.c.client.collect.assert_awaited_once()

    async def test_failed_password_persists(self):
        self.c.client.collect.side_effect = LoginError()
        with self.assertRaises(AuthFailed):
            await self.c._async_update_data()
        with self.assertRaises(AuthFailed):
            await self.restart()
        self.c.client.collect.assert_awaited_once()

    async def test_warm_restart(self):
        self.c.client.collect.return_value = {"water": {}, "temperature": {}}
        await self.c._async_update_data()
        self.assertEqual(datetime.fromtimestamp(self.c.cache["next"], ZONE).hour, 8)
        await self.restart()
        self.c.client.collect.assert_awaited_once()
        self.assertEqual(self.c.publish_statistics.call_count, 2)
        await self.c._async_update_data()
        self.assertEqual(self.c.publish_statistics.call_count, 2)

    async def test_warning_names_the_error(self):
        for err, shown in [
            (TimeoutError(), "TimeoutError"),
            (PortalError("Unexpected columns"), "PortalError: Unexpected columns"),
            (ValueError("page text"), "ValueError"),
        ]:
            self.c.cache = {"water": {}, "temperature": {}, "last_success": 0, "next": 0}
            self.c.client.collect.side_effect = err
            with self.assertLogs(level="WARNING") as logs:
                await self.c._async_update_data()
            self.assertIn(f"(retry_pending, {shown}),", logs.output[0])
            self.assertNotIn("page text", logs.output[0])

    def test_dst(self):
        for month, day, hours in [(3, 28, 23), (10, 24, 25)]:
            last = datetime(2026, month, day, 8, tzinfo=ZONE).timestamp()
            self.assertEqual(scheduled_after(last, "08:00:00") - last, hours * 3600)
            special = datetime.fromtimestamp(scheduled_after(last, "02:30:00"), ZONE)
            self.assertEqual(special.hour, 3 if month == 3 else 2)
            self.assertEqual(special.fold, 0)

    async def test_upgrade_schedule_retry_and_recovery(self):
        last = datetime(2026, 5, 1, 18, tzinfo=ZONE).timestamp()
        self.c.store.async_load.return_value = {
            "water": {},
            "temperature": {},
            "next": last + 86400,
        }
        with patch.dict(
            self.c._async_update_data.__func__.__globals__, time=lambda: now
        ):
            now = last + 3600
            result = await self.c._async_update_data()
            self.assertEqual(result["last_success"].timestamp(), last)
            self.assertEqual(result["next_refresh"].timestamp(), last + 14 * 3600)
            self.c.client.collect.assert_not_awaited()
            now = last + 14 * 3600 - 30
            await self.c._async_update_data()
            self.assertEqual(self.c.update_interval.total_seconds(), 31)
            now += 30
            self.c.client.collect.side_effect = [
                TimeoutError(),
                TimeoutError(),
                TimeoutError(),
                Throttled(90000),
                {"water": {}, "temperature": {}},
            ]
            for count, delay in enumerate([21600, 43200, 86400, 90000], 1):
                result = await self.c._async_update_data()
                self.assertEqual(result["failures"], count)
                self.assertEqual(
                    result["connection_status"],
                    "rate_limited" if count == 4 else "retry_pending",
                )
                self.assertEqual(result["next_refresh"].timestamp(), now + delay)
                self.c.config_entry.options["refresh_time"] = "07:25:00"
                now += delay - 1
                await self.restart()
                self.assertEqual(self.c.client.collect.await_count, count)
                now += 1
            result = await self.c._async_update_data()
            self.assertEqual(result["failures"], 0)
            self.assertEqual(result["connection_status"], "connected")
            self.assertEqual(
                result["next_refresh"].timestamp(), scheduled_after(now, "07:25:00")
            )
