"""Single serialized refresh per apartment, with a persistent cooldown."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import logging
from time import time

import aiohttp
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import DEFAULT_REFRESH, DOMAIN
from .data import ZONE, scheduled_after, series, values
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

    def cached_data(self, today):
        cache = self.cache
        due = cache.get("retry") or cache["next"]
        # HA rounds refresh timers to whole seconds. Recheck locally at least hourly.
        self.update_interval = timedelta(seconds=max(2, min(3600, due - time() + 1)))
        return {
            **values(cache, today),
            "last_success": datetime.fromtimestamp(cache["last_success"], timezone.utc),
            "next_refresh": datetime.fromtimestamp(due, timezone.utc),
            "connection_status": cache.get(
                "status", "retry_pending" if cache.get("retry") else "connected"
            ),
            "failures": cache.get("failures", 0),
        }

    async def _async_update_data(self):
        startup = self.cache is None
        if startup:
            self.cache = await self.store.async_load() or {}
        cache = self.cache
        # Preserve the v0.1 tariff before the next month replaces it.
        if cache.get("rates_month") and cache.get("rates"):
            cache.setdefault("monthly_rates", {})[cache["rates_month"]] = cache["rates"]
        now = time()
        today = datetime.fromtimestamp(now, ZONE).date()
        refresh_time = self.config_entry.options.get("refresh_time", DEFAULT_REFRESH)
        if "next" in cache:
            # v0.2 stored exactly 24 hours after the successful fetch.
            cache.setdefault("last_success", cache["next"] - 86400)
            cache["next"] = scheduled_after(cache["last_success"], refresh_time)
        if cache.get("auth_failed") == self.config_entry.data.get("revision", 0):
            raise ConfigEntryAuthFailed("Check CompWell credentials")
        # A new credential revision must be validated even if the schedule changed.
        reauth = cache.pop("auth_failed", None) is not None
        if now < cache.get("retry", 0):
            if "last_success" in cache:
                return self.cached_data(today)
            raise UpdateFailed(
                "CompWell cooldown active", retry_after=cache["retry"] - now
            )
        if not reauth and not cache.get("retry") and now < cache.get("next", 0):
            if startup:
                self.publish_statistics(cache, today, backfill=True)
            return self.cached_data(today)
        try:
            new = await self.client.collect(today, deepcopy(cache))
        except LoginError:
            cache["auth_failed"] = self.config_entry.data.get("revision", 0)
            cache.update(
                status="authentication_required", failures=cache.get("failures", 0) + 1
            )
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
            failures = cache.get("failures", 0) + 1
            delay = (
                err.seconds
                if isinstance(err, Throttled)
                else 21600 * 2 ** min(failures - 1, 2)
            )
            cache.update(
                retry=time() + delay,
                failures=failures,
                status="rate_limited"
                if isinstance(err, Throttled)
                else "retry_pending",
            )
            await self.store.async_save(cache)
            if "last_success" in cache:
                # Only our own messages are fixed text. Others may quote the page.
                error = type(err).__name__
                if isinstance(err, PortalError) and str(err):
                    error += f": {err}"
                _LOGGER.warning(
                    "CompWell refresh failed (%s, %s), "
                    "using cached readings for %s seconds",
                    cache["status"],
                    error,
                    delay,
                )
                return self.cached_data(today)
            raise UpdateFailed(
                "CompWell report unavailable", retry_after=delay
            ) from None
        finished = time()
        new.update(
            last_success=finished,
            next=scheduled_after(finished, refresh_time),
            failures=0,
            retry=0,
            status="connected",
        )
        new.pop("auth_failed", None)
        # A new summary can fill months before the recent window.
        backfill = startup or new.get("history") != cache.get("history")
        self.cache = new
        await self.store.async_save(new)
        self.publish_statistics(new, today, backfill=backfill)
        return self.cached_data(today)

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
