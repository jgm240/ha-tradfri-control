"""Find IKEA remotes and buttons in Home Assistant's device registry, whichever Zigbee integration owns them."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .models import IkeaModel, match_model
from .pairing import NETWORK_Z2M, NETWORK_ZHA, network_of

SOURCE_ZHA = "zha"
SOURCE_Z2M = "z2m"
SOURCE_OTHER = "other"


@dataclass(frozen=True)
class Recognized:
    """An IKEA remote/button found in the device registry."""

    device_id: str
    name: str
    model: IkeaModel
    source: str
    identifiers: frozenset[tuple[str, str]]


def _source(identifiers: set[tuple[str, str]]) -> str:
    network = network_of(identifiers)  # Zigbee2MQTT devices are created by the MQTT integration
    return {NETWORK_ZHA: SOURCE_ZHA, NETWORK_Z2M: SOURCE_Z2M}.get(network or "", SOURCE_OTHER)


def find_devices(hass: HomeAssistant) -> dict[str, Recognized]:
    """All recognised IKEA remotes and buttons, keyed by device registry id."""
    found: dict[str, Recognized] = {}
    for device in dr.async_get(hass).devices.values():
        if device.disabled:
            continue
        model = match_model(device.manufacturer, device.model, device.model_id)
        if model is None:
            continue
        found[device.id] = Recognized(
            device_id=device.id,
            name=device.name_by_user or device.name or model.name,
            model=model,
            source=_source(set(device.identifiers)),
            identifiers=frozenset(device.identifiers),
        )
    return found
