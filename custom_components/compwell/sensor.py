"""CompWell sensors. Never expose the account or credentials as attributes."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities):
    sensors = []

    def add(key, name, unit=None, device=None, state=None):
        sensors.append(CompWellSensor(entry, key, name, unit, device, state))

    for key, label in (
        ("cold", "Cold water"),
        ("hot", "Hot water"),
        ("water", "Water"),
    ):
        add(
            key + "_total",
            label + " total",
            "L",
            SensorDeviceClass.WATER,
            SensorStateClass.TOTAL_INCREASING,
        )
        add(key + "_month", label + " this month", "L", SensorDeviceClass.WATER)
        add(key + "_yesterday", label + " yesterday", "L", SensorDeviceClass.WATER)
        add(
            key + "_cost",
            label + " estimated cost this month",
            "SEK",
            SensorDeviceClass.MONETARY,
        )
        if key != "water":
            add(key + "_rate", label + " price", "SEK/m³")
    add(
        "temperature",
        "Indoor temperature yesterday",
        "°C",
        SensorDeviceClass.TEMPERATURE,
        SensorStateClass.MEASUREMENT,
    )
    add("water_date", "Last water reading", device=SensorDeviceClass.DATE)
    add("temperature_date", "Last temperature reading", device=SensorDeviceClass.DATE)
    add("last_success", "Last successful sync", device=SensorDeviceClass.TIMESTAMP)
    add("next_refresh", "Next refresh", device=SensorDeviceClass.TIMESTAMP)
    add("connection_status", "Connection status")
    add("failures", "Consecutive failures")
    async_add_entities(sensors)


class CompWellSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, entry, key, name, unit, device, state):
        super().__init__(entry.runtime_data)
        self.key = key
        if key in ("last_success", "next_refresh", "connection_status", "failures"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="CompWell"
        )
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device
        self._attr_state_class = state

    @property
    def available(self):
        if self.entity_category == EntityCategory.DIAGNOSTIC:
            return True
        return super().available and self.native_value is not None

    @property
    def native_value(self):
        if "auth_failed" in self.coordinator.cache:
            if self.key == "next_refresh":
                return None
            if self.key in ("connection_status", "failures"):
                return self.coordinator.cache[
                    "status" if self.key == "connection_status" else "failures"
                ]
        return self.coordinator.data.get(self.key)
