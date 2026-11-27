"""One event entity per recognised remote: every button press shows up as a typed event on the device."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TradfriConfigEntry
from .const import SIGNAL_BUTTON, UNRECOGNIZED
from .recognition import Recognized


async def async_setup_entry(hass: HomeAssistant, entry: TradfriConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Attach button event entities; more are added later as new IKEA devices appear."""
    entry.runtime_data.register_entity_adder(async_add_entities)


class TradfriButtonEvent(EventEntity):
    """The buttons of one IKEA remote, attached to the device the Zigbee integration already created."""

    _attr_has_entity_name = True
    _attr_translation_key = "button"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_should_poll = False

    def __init__(self, rec: Recognized) -> None:
        self._device_id = rec.device_id
        self._attr_unique_id = f"{rec.device_id}_button"
        self._attr_event_types = [*rec.model.buttons, UNRECOGNIZED]
        self._attr_device_info = DeviceInfo(identifiers=set(rec.identifiers))

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_BUTTON.format(device_id=self._device_id), self._on_button)
        )

    @callback
    def _on_button(self, action: str, extra: dict[str, Any]) -> None:
        self._trigger_event(action, extra or None)
        self.async_write_ha_state()
