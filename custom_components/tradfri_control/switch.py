"""A switch that opens and closes the Zigbee pairing window."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TradfriConfigEntry
from .const import DOMAIN, SIGNAL_PAIRING
from .pairing import available_networks
from .runtime import Manager


async def async_setup_entry(hass: HomeAssistant, entry: TradfriConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([TradfriPairingSwitch(entry.runtime_data, entry.entry_id)])


class TradfriPairingSwitch(SwitchEntity):
    """On while the pairing window is open. Turning it on opens it on every available Zigbee network."""

    _attr_has_entity_name = True
    _attr_translation_key = "pairing"
    _attr_should_poll = False

    def __init__(self, manager: Manager, entry_id: str) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry_id}_pairing"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)}, name="TRADFRI Control", entry_type=DeviceEntryType.SERVICE
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_PAIRING, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # Still usable (to turn it off) while open, even if the network vanished meanwhile.
        return self._manager.pairing is not None or bool(available_networks(self.hass))

    @property
    def is_on(self) -> bool:
        return self._manager.pairing is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        session = self._manager.pairing
        if session is None:
            return None
        names = {d.device_id: d.name for d in self._joined_devices()}
        return {
            "networks": session.networks,
            "ends_at": session.ends_at.isoformat(),
            "joined_devices": [names.get(d, d) for d in session.joined],
        }

    def _joined_devices(self):
        from .pairing import zigbee_devices

        return zigbee_devices(self.hass)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_start_pairing()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_stop_pairing()
