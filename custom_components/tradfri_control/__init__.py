"""TRADFRI Control: recognises IKEA remotes in Home Assistant and links their buttons to any entity."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .runtime import Manager

PLATFORMS = [Platform.EVENT]

type TradfriConfigEntry = ConfigEntry[Manager]


async def async_setup_entry(hass: HomeAssistant, entry: TradfriConfigEntry) -> bool:
    manager = Manager(hass, entry)
    entry.runtime_data = manager
    await manager.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TradfriConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def _options_updated(hass: HomeAssistant, entry: TradfriConfigEntry) -> None:
    """Links changed: reload so they take effect."""
    await hass.config_entries.async_reload(entry.entry_id)
