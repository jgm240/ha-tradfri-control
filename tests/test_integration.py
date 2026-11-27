"""The integration running inside a real Home Assistant instance (the official test harness)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.tradfri_control.const import CONF_LINKS, DOMAIN, EVENT_BUTTON

IEEE = "00:0b:57:ff:fe:aa:bb:cc"


def _add_device(hass: HomeAssistant, source_entry: MockConfigEntry, *, domain: str, ident: str, manufacturer: str, model: str, name: str, model_id: str | None = None):
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=source_entry.entry_id,
        identifiers={(domain, ident)},
        manufacturer=manufacturer,
        model=model,
        model_id=model_id,
        name=name,
    )


async def _setup(hass: HomeAssistant, links: list[dict[str, Any]] | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="TRADFRI Control", data={}, options={CONF_LINKS: links or []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def zha_remote(hass: HomeAssistant):
    """A SYMFONISK gen 2 as ZHA registers it (ZHA reports the Zigbee model id and 'IKEA of Sweden')."""
    zha = MockConfigEntry(domain="zha", title="ZHA")
    zha.add_to_hass(hass)
    return _add_device(hass, zha, domain="zha", ident=IEEE, manufacturer="IKEA of Sweden", model="SYMFONISK sound remote gen2", name="Desk remote")


def _zha_event(device, **data: Any) -> dict[str, Any]:
    return {"device_ieee": IEEE, "device_id": device.id, "unique_id": f"{IEEE}:1:0x0006", "endpoint_id": 1, "args": [], "params": {}, **data}


async def test_recognises_the_remote_and_attaches_a_button_event_entity(hass: HomeAssistant, zha_remote) -> None:
    await _setup(hass)
    ent_reg = er.async_get(hass)
    entries = er.async_entries_for_device(ent_reg, zha_remote.id)
    event_entities = [e for e in entries if e.domain == "event" and e.platform == DOMAIN]
    assert len(event_entities) == 1, "the event entity must hang off the device ZHA created, not a new device"
    state = hass.states.get(event_entities[0].entity_id)
    assert state is not None
    assert state.attributes["event_types"][:3] == ["toggle", "track_previous", "track_next"]
    assert "dots_1_initial_press" in state.attributes["event_types"]
    assert "unrecognized" in state.attributes["event_types"]
    assert not [d for d in dr.async_get(hass).devices.values() if (DOMAIN, zha_remote.id) in d.identifiers]


async def test_ignores_non_ikea_and_unsupported_devices(hass: HomeAssistant) -> None:
    zha = MockConfigEntry(domain="zha", title="ZHA")
    zha.add_to_hass(hass)
    _add_device(hass, zha, domain="zha", ident="aa", manufacturer="Philips", model="SYMFONISK sound remote gen2", name="Not IKEA")
    _add_device(hass, zha, domain="zha", ident="bb", manufacturer="IKEA of Sweden", model="TRADFRI bulb E27 WS opal 980lm", name="A bulb")
    await _setup(hass)
    assert not [e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN and e.domain == "event"]


async def test_button_press_fires_event_updates_entity_and_dedupes(hass: HomeAssistant, zha_remote) -> None:
    await _setup(hass)
    fired = []
    hass.bus.async_listen(EVENT_BUTTON, lambda e: fired.append(e.data))

    press = _zha_event(zha_remote, cluster_id=6, command="toggle")
    hass.bus.async_fire("zha_event", press)
    hass.bus.async_fire("zha_event", press)  # the remote's twin frame, a millisecond later
    await hass.async_block_till_done()
    assert [f["action"] for f in fired] == ["toggle"], "the duplicate frame must be dropped"
    assert fired[0]["model"] == "E2123" and fired[0]["device_id"] == zha_remote.id

    entity_id = next(e.entity_id for e in er.async_get(hass).entities.values() if e.platform == DOMAIN and e.domain == "event")
    assert hass.states.get(entity_id).attributes["event_type"] == "toggle"

    await asyncio.sleep(0.15)  # a deliberate second press is not a duplicate
    hass.bus.async_fire("zha_event", press)
    await hass.async_block_till_done()
    assert [f["action"] for f in fired] == ["toggle", "toggle"]


async def test_unrecognised_events_are_reported_not_guessed(hass: HomeAssistant, zha_remote) -> None:
    await _setup(hass)
    fired = []
    hass.bus.async_listen(EVENT_BUTTON, lambda e: fired.append(e.data))
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=8, command="move", params={"move_mode": 9}))
    hass.bus.async_fire("zha_event", {"device_ieee": IEEE, "device_id": zha_remote.id, "device_event_type": "device_offline"})
    await hass.async_block_till_done()
    assert [f["action"] for f in fired] == ["unrecognized"]
    assert fired[0]["raw"]["command"] == "move"


async def test_link_toggles_an_outlet_when_the_button_is_pressed(hass: HomeAssistant, zha_remote) -> None:
    hass.states.async_set("switch.coffee_machine", "off")
    await _setup(hass, [{"id": "l1", "device_id": zha_remote.id, "button": "toggle", "entity_id": "switch.coffee_machine", "action": "toggle"}])
    calls = async_mock_service(hass, "switch", "toggle")
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=6, command="toggle"))
    await hass.async_block_till_done()
    assert len(calls) == 1 and calls[0].data == {"entity_id": "switch.coffee_machine"}


async def test_volume_buttons_dim_a_light_and_other_buttons_do_nothing(hass: HomeAssistant, zha_remote) -> None:
    calls = async_mock_service(hass, "light", "turn_on")
    hass.states.async_set("light.lamp", "on", {"brightness": 100})
    await _setup(hass, [
        {"id": "up", "device_id": zha_remote.id, "button": "volume_up", "entity_id": "light.lamp", "action": "brightness_up", "step": 20},
        {"id": "dn", "device_id": zha_remote.id, "button": "volume_down", "entity_id": "light.lamp", "action": "brightness_down", "step": 20},
    ])
    up = _zha_event(zha_remote, cluster_id=8, command="move_with_on_off", params={"move_mode": 0, "rate": 83})
    hass.bus.async_fire("zha_event", up)
    await hass.async_block_till_done()
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=6, command="toggle"))  # unlinked button
    await hass.async_block_till_done()
    assert [c.data["brightness_step_pct"] for c in calls] == [20]


async def test_links_only_fire_for_their_own_remote(hass: HomeAssistant, zha_remote) -> None:
    zha = MockConfigEntry(domain="zha", title="ZHA 2")
    zha.add_to_hass(hass)
    other = _add_device(hass, zha, domain="zha", ident="11:22", manufacturer="IKEA of Sweden", model="TRADFRI remote control", name="Other")
    calls = async_mock_service(hass, "light", "toggle")
    hass.states.async_set("light.lamp", "off")
    await _setup(hass, [{"id": "l", "device_id": zha_remote.id, "button": "toggle", "entity_id": "light.lamp", "action": "toggle"}])
    hass.bus.async_fire("zha_event", {"device_ieee": "11:22", "device_id": other.id, "endpoint_id": 1, "cluster_id": 6, "command": "toggle", "args": [], "params": {}})
    await hass.async_block_till_done()
    assert not calls


async def test_hold_repeats_until_release(hass: HomeAssistant, zha_remote, monkeypatch) -> None:
    from custom_components.tradfri_control import runtime
    monkeypatch.setattr(runtime, "REPEAT_INTERVAL_S", 0.02)
    calls = async_mock_service(hass, "light", "turn_on")
    hass.states.async_set("light.lamp", "on", {"brightness": 50})
    await _setup(hass, [{"id": "h", "device_id": zha_remote.id, "button": "volume_up_hold", "entity_id": "light.lamp", "action": "brightness_up", "step": 5, "repeat": True}])
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=8, command="move", params={"move_mode": 0}))
    await asyncio.sleep(0.2)
    assert len(calls) >= 4, "should have repeated while held"
    # The SYMFONISK gen 2 sends no release; any stop-type press (here: a dots release) ends the hold.
    hass.bus.async_fire("zha_event", {**_zha_event(zha_remote), "command": "short_release", "endpoint_id": 2, "cluster_id": 64640})
    await hass.async_block_till_done()
    count = len(calls)
    await asyncio.sleep(0.15)
    assert len(calls) == count, "repeating must stop on release"


async def test_zigbee2mqtt_style_event_entity_is_recognised(hass: HomeAssistant) -> None:
    """Z2M registers the device under the MQTT integration, with a description + E-code as the model, and an event entity."""
    mqtt = MockConfigEntry(domain="mqtt", title="MQTT")
    mqtt.add_to_hass(hass)
    device = _add_device(hass, mqtt, domain="mqtt", ident="zigbee2mqtt_0xabc", manufacturer="IKEA", model="SYMFONISK sound remote, gen 2", model_id="E2123", name="Z2M remote")
    ent = er.async_get(hass).async_get_or_create("event", "mqtt", "0xabc_action", device_id=device.id, suggested_object_id="z2m_remote_action", config_entry=mqtt)
    hass.states.async_set("switch.fan", "off")
    hass.states.async_set(ent.entity_id, "2026-01-01T00:00:00.000+00:00", {"event_type": "toggle"})
    await _setup(hass, [{"id": "z", "device_id": device.id, "button": "volume_up", "entity_id": "switch.fan", "action": "toggle"}])
    calls = async_mock_service(hass, "switch", "toggle")
    hass.states.async_set(ent.entity_id, "2026-01-01T00:00:05.000+00:00", {"event_type": "volume_up"})
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_device_added_later_gets_its_entity(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert not [e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN and e.domain == "event"]
    zha = MockConfigEntry(domain="zha", title="ZHA")
    zha.add_to_hass(hass)
    _add_device(hass, zha, domain="zha", ident="new", manufacturer="IKEA of Sweden", model="TRADFRI on/off switch", name="Late switch")
    await hass.async_block_till_done()
    assert [e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN and e.domain == "event"]


async def test_unloads_cleanly_and_stops_listening(hass: HomeAssistant, zha_remote) -> None:
    hass.states.async_set("switch.x", "off")
    entry = await _setup(hass, [{"id": "l", "device_id": zha_remote.id, "button": "toggle", "entity_id": "switch.x", "action": "toggle"}])
    calls = async_mock_service(hass, "switch", "toggle")
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=6, command="toggle"))
    await hass.async_block_till_done()
    assert not calls


async def test_a_missing_target_entity_does_not_crash(hass: HomeAssistant, zha_remote, caplog) -> None:
    await _setup(hass, [{"id": "l", "device_id": zha_remote.id, "button": "toggle", "entity_id": "switch.gone", "action": "toggle"}])
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=6, command="toggle"))
    await hass.async_block_till_done()
    assert "switch.gone does not exist" in caplog.text


async def test_malformed_stored_links_are_dropped_individually(hass: HomeAssistant, zha_remote, caplog) -> None:
    hass.states.async_set("switch.ok", "off")
    await _setup(hass, [
        {"nonsense": True},
        {"id": "bad", "device_id": zha_remote.id, "button": "toggle", "entity_id": "switch.ok", "action": "brightness_up"},  # wrong domain for action
        {"id": "good", "device_id": zha_remote.id, "button": "toggle", "entity_id": "switch.ok", "action": "toggle"},
    ])
    calls = async_mock_service(hass, "switch", "toggle")
    hass.bus.async_fire("zha_event", _zha_event(zha_remote, cluster_id=6, command="toggle"))
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert "Ignoring an invalid TRADFRI Control link" in caplog.text
