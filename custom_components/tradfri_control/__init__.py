"""TRADFRI Control: recognises IKEA remotes in Home Assistant and links their buttons to any entity."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.typing import ConfigType

from .const import DEFAULT_PAIRING_SECONDS, DOMAIN, MAX_PAIRING_SECONDS
from .pairing import NETWORK_Z2M, NETWORK_ZHA
from .runtime import Manager

PLATFORMS = [Platform.EVENT, Platform.SWITCH]

SERVICE_PAIR = "pair"
SERVICE_STOP_PAIRING = "stop_pairing"
PAIR_SCHEMA = vol.Schema(
    {
        vol.Optional("duration", default=DEFAULT_PAIRING_SECONDS): vol.All(vol.Coerce(int), vol.Range(min=10, max=MAX_PAIRING_SECONDS)),
        vol.Optional("network"): vol.In([NETWORK_ZHA, NETWORK_Z2M]),
    }
)

type TradfriConfigEntry = ConfigEntry[Manager]


def _loaded_manager(hass: HomeAssistant) -> Manager:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("TRADFRI Control is not set up")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once; they act on the single config entry."""

    async def _pair(call: ServiceCall) -> None:
        network = call.data.get("network")
        await _loaded_manager(hass).async_start_pairing([network] if network else None, call.data["duration"])

    async def _stop(call: ServiceCall) -> None:
        await _loaded_manager(hass).async_stop_pairing()

    hass.services.async_register(DOMAIN, SERVICE_PAIR, _pair, schema=PAIR_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_STOP_PAIRING, _stop)
    return True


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
