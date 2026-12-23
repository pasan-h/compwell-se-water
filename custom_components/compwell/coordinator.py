"""Single serialized refresh per apartment, with a persistent cooldown."""

from copy import deepcopy
from datetime import datetime, timedelta
import logging
from time import time

import aiohttp
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import DOMAIN
from .data import ZONE, series, values
from .portal import Client, LoginError, PortalError, Throttled

_LOGGER = logging.getLogger(__name__)


class CompWellCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(hours=1),
            always_update=False,
        )
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.client = Client(async_create_clientsession(hass), entry.data)
        self.cache = None

    async def _async_update_data(self):
        startup = self.cache is None
        if startup:
            self.cache = await self.store.async_load() or {}
        cache = self.cache
        # Preserve the v0.1 tariff before the next month replaces it.
        if cache.get("rates_month") and cache.get("rates"):
            cache.setdefault("monthly_rates", {})[cache["rates_month"]] = cache["rates"]
        now = time()
        today = datetime.now(ZONE).date()
        if cache.get("auth_failed") == self.config_entry.data.get("revision", 0):
            raise ConfigEntryAuthFailed("Check CompWell credentials")
        if now < cache.get("retry", 0):
            raise UpdateFailed(
                "CompWell cooldown active", retry_after=cache["retry"] - now
            )
        if now < cache.get("next", 0):
            if startup:
                self.publish_statistics(cache, today, backfill=True)
            return values(cache, today)
        try:
            new = await self.client.collect(today, deepcopy(cache))
        except LoginError:
            cache["auth_failed"] = self.config_entry.data.get("revision", 0)
            await self.store.async_save(cache)
            raise ConfigEntryAuthFailed("Check CompWell credentials") from None
        except (
            PortalError,
            aiohttp.ClientError,
            TimeoutError,
            ValueError,
            KeyError,
            IndexError,
            AttributeError,
        ) as err:
            self.client.signed_in = False
            failures = min(cache.get("failures", 0) + 1, 3)
            delay = (
                err.seconds
                if isinstance(err, Throttled)
                else 21600 * 2 ** (failures - 1)
            )
            cache.update(retry=now + delay, failures=failures)
            await self.store.async_save(cache)
            raise UpdateFailed(
                "CompWell report unavailable", retry_after=delay
            ) from None
        new.update(next=time() + 86400, failures=0, retry=0)
        new.pop("auth_failed", None)
        self.cache = new
        await self.store.async_save(new)
        self.publish_statistics(new, today, backfill=startup)
        return values(new, today)

    def publish_statistics(self, cache, today, *, backfill=False):
        for key, points in series(cache, today):
            temperature = key.endswith("temperature")
            money = key.endswith("cost")
            unit = (
                "°C"
                if temperature
                else "SEK"
                if money
                else "m³"
                if key.startswith("monthly")
                else "L"
            )
            metadata = dict(
                source=DOMAIN,
                statistic_id=f"{DOMAIN}:{self.config_entry.entry_id.lower()}_{key}",
                name=f"CompWell {key.replace('_', ' ')}",
                unit_of_measurement=unit,
                unit_class="temperature"
                if temperature
                else None
                if money
                else "volume",
                mean_type=StatisticMeanType.ARITHMETIC
                if temperature
                else StatisticMeanType.NONE,
                has_sum=not temperature,
            )
            # Re-submit the recent window so late values replace the same timestamps.
            async_add_external_statistics(
                self.hass, metadata, points if backfill else points[-64:]
            )
