"""CompWell apartment reports."""

DOMAIN = "compwell"
DEFAULT_REFRESH = "08:00:00"


async def async_setup_entry(hass, entry):
    from homeassistant.helpers.importlib import async_import_module

    module = await async_import_module(hass, f"{__package__}.coordinator")
    coordinator = module.CompWellCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, ["sensor"])


async def async_remove_entry(hass, entry):
    from homeassistant.helpers.storage import Store

    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
