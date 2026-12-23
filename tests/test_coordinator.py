"""Exercise the actual refresh method with in-memory HA dependencies."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from time import time

from custom_components.compwell.portal import LoginError, Throttled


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
        self.c.config_entry = SimpleNamespace(data={})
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
        self.assertGreater(self.c.cache["next"] - time(), 86390)
        await self.restart()
        self.c.client.collect.assert_awaited_once()
        self.assertEqual(self.c.publish_statistics.call_count, 2)
        await self.c._async_update_data()
        self.assertEqual(self.c.publish_statistics.call_count, 2)
