"""Pairing: ask the Zigbee integration Home Assistant already uses to open its pairing window.

This integration has no radio of its own. ZHA exposes ``zha.permit``; Zigbee2MQTT listens for a
``permit_join`` request on MQTT. Which of them exist is worked out from what is loaded in Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntry

from .const import MAX_PAIRING_SECONDS, Z2M_BASE_TOPIC

NETWORK_ZHA = "zha"
NETWORK_Z2M = "z2m"
NETWORK_NAMES = {NETWORK_ZHA: "ZHA", NETWORK_Z2M: "Zigbee2MQTT"}

Z2M_ID_PREFIX = "zigbee2mqtt_"


def network_of(identifiers: set[tuple[str, str]] | frozenset[tuple[str, str]]) -> str | None:
    """Which Zigbee network a registry device belongs to, or None if it is not a Zigbee device."""
    for domain, ident in identifiers:
        if domain == "zha":
            return NETWORK_ZHA
        if domain == "mqtt" and str(ident).startswith(Z2M_ID_PREFIX):
            return NETWORK_Z2M
    return None


@dataclass(frozen=True)
class ZigbeeDevice:
    """A Zigbee device seen in the device registry."""

    device_id: str
    name: str
    manufacturer: str
    model: str
    network: str


def zigbee_devices(hass: HomeAssistant) -> list[ZigbeeDevice]:
    """Every Zigbee device (from ZHA or Zigbee2MQTT) in the device registry, coordinators excluded."""
    out: list[ZigbeeDevice] = []
    for device in dr.async_get(hass).devices.values():
        network = network_of(device.identifiers)
        if network is None or device.disabled or _is_coordinator(device):
            continue
        out.append(
            ZigbeeDevice(
                device_id=device.id,
                name=device.name_by_user or device.name or "Unnamed device",
                manufacturer=device.manufacturer or "",
                model=device.model or "",
                network=network,
            )
        )
    return sorted(out, key=lambda d: d.name.lower())


def _is_coordinator(device: DeviceEntry) -> bool:
    """ZHA and Zigbee2MQTT both register the coordinator as a device; it is not something you pair or link."""
    return "coordinator" in (device.model or "").lower() or "coordinator" in (device.name or "").lower()


def available_networks(hass: HomeAssistant) -> list[str]:
    """Networks that can open a pairing window right now."""
    found: list[str] = []
    if any(e.state is ConfigEntryState.LOADED for e in hass.config_entries.async_entries("zha")):
        found.append(NETWORK_ZHA)
    mqtt_loaded = any(e.state is ConfigEntryState.LOADED for e in hass.config_entries.async_entries("mqtt"))
    # Zigbee2MQTT is only a set of MQTT devices, so it is recognised by having some.
    if mqtt_loaded and any(
        network_of(d.identifiers) == NETWORK_Z2M for d in dr.async_get(hass).devices.values()
    ):
        found.append(NETWORK_Z2M)
    return found


async def async_permit_join(hass: HomeAssistant, network: str, seconds: int) -> None:
    """Open (or, with 0 seconds, close) the pairing window on one network."""
    seconds = max(0, min(MAX_PAIRING_SECONDS, int(seconds)))
    if network == NETWORK_ZHA:
        await hass.services.async_call("zha", "permit", {"duration": seconds}, blocking=True)
    elif network == NETWORK_Z2M:
        await hass.services.async_call(
            "mqtt",
            "publish",
            {"topic": f"{Z2M_BASE_TOPIC}/bridge/request/permit_join", "payload": json.dumps({"time": seconds})},
            blocking=True,
        )
    else:
        raise ValueError(f"Unknown Zigbee network {network!r}")
