"""Seeing Zigbee devices and pairing new ones, through ZHA and Zigbee2MQTT."""

from __future__ import annotations

from datetime import timedelta
import json
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.tradfri_control.const import CONF_LINKS, DOMAIN, EVENT_DEVICE_PAIRED, IDENTIFY_GRACE_S
from custom_components.tradfri_control.pairing import (
    NETWORK_Z2M,
    NETWORK_ZHA,
    available_networks,
    network_of,
    zigbee_devices,
)

SWITCH = "switch.tradfri_control_pairing_mode"


@pytest.fixture(autouse=True)
async def _release_fake_entries(hass: HomeAssistant):
    """The fake LOADED zha/mqtt entries were never really set up; don't let the real components try to unload them."""
    yield
    for entry in hass.config_entries.async_entries():
        if entry.domain in ("zha", "mqtt", "hue") and entry.state is ConfigEntryState.LOADED:
            entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


def _loaded(hass: HomeAssistant, domain: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=domain, title=domain, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


def _device(hass: HomeAssistant, entry: MockConfigEntry, ident: str, *, domain: str | None = None, **kw):
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(domain or entry.domain, ident)}, **kw
    )


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="TRADFRI Control", data={}, options={CONF_LINKS: []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def zha(hass):
    return _loaded(hass, "zha")


@pytest.fixture
def z2m(hass):
    mqtt = _loaded(hass, "mqtt")
    _device(hass, mqtt, "zigbee2mqtt_0x1", name="Existing Z2M lamp", manufacturer="IKEA", model="TRADFRI bulb")
    return mqtt


# ───────────────────────── seeing what exists ─────────────────────────


def test_network_of_identifiers() -> None:
    assert network_of({("zha", "00:11")}) == NETWORK_ZHA
    assert network_of({("mqtt", "zigbee2mqtt_0xabc")}) == NETWORK_Z2M
    assert network_of({("mqtt", "some_other_mqtt_device")}) is None
    assert network_of({("hue", "abc")}) is None
    assert network_of(set()) is None


async def test_networks_are_detected_from_what_is_loaded(hass: HomeAssistant) -> None:
    assert available_networks(hass) == []
    unloaded = MockConfigEntry(domain="zha", title="ZHA", state=ConfigEntryState.SETUP_ERROR)
    unloaded.add_to_hass(hass)
    assert available_networks(hass) == [], "a ZHA entry that failed to load cannot open pairing"
    mqtt = _loaded(hass, "mqtt")
    assert available_networks(hass) == [], "MQTT alone is not Zigbee2MQTT"
    _device(hass, mqtt, "not_zigbee", name="Some MQTT sensor")
    assert available_networks(hass) == []
    _device(hass, mqtt, "zigbee2mqtt_0xaa", name="A Z2M device")
    assert available_networks(hass) == [NETWORK_Z2M]
    _loaded(hass, "zha")
    assert available_networks(hass) == [NETWORK_ZHA, NETWORK_Z2M]


async def test_lists_zigbee_devices_but_not_coordinators_or_other_integrations(hass: HomeAssistant, zha, z2m) -> None:
    _device(hass, zha, "00:aa", name="Desk remote", manufacturer="IKEA of Sweden", model="SYMFONISK sound remote gen2")
    _device(hass, zha, "00:bb", name="Coordinator", manufacturer="Nabu Casa", model="Home Assistant Connect ZBT-1 (coordinator)")
    _device(hass, zha, "00:cc", name="Disabled", manufacturer="X", model="Y", disabled_by=dr.DeviceEntryDisabler.USER)
    hue = _loaded(hass, "hue")
    _device(hass, hue, "bridge", name="Hue bridge", manufacturer="Signify", model="Bridge")
    names = [d.name for d in zigbee_devices(hass)]
    assert names == ["Desk remote", "Existing Z2M lamp"]


# ───────────────────────── opening and closing the window ─────────────────────────


async def test_pairing_opens_zha_and_closes_it(hass: HomeAssistant, zha) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    session = await manager.async_start_pairing()
    assert [c.data for c in permit] == [{"duration": 120}] and session.networks == [NETWORK_ZHA]
    assert manager.pairing is session
    await manager.async_stop_pairing()
    assert [c.data for c in permit] == [{"duration": 120}, {"duration": 0}], "stopping must really close the radio's window"
    assert manager.pairing is None


async def test_pairing_opens_zigbee2mqtt_through_mqtt(hass: HomeAssistant, z2m) -> None:
    publish = async_mock_service(hass, "mqtt", "publish")
    manager = (await _setup(hass)).runtime_data
    await manager.async_start_pairing(seconds=90)
    assert publish[0].data["topic"] == "zigbee2mqtt/bridge/request/permit_join"
    assert json.loads(publish[0].data["payload"]) == {"time": 90}
    await manager.async_stop_pairing()
    assert json.loads(publish[1].data["payload"]) == {"time": 0}


async def test_both_networks_open_together_unless_one_is_chosen(hass: HomeAssistant, zha, z2m) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    publish = async_mock_service(hass, "mqtt", "publish")
    manager = (await _setup(hass)).runtime_data
    session = await manager.async_start_pairing()
    assert session.networks == [NETWORK_ZHA, NETWORK_Z2M] and len(permit) == 1 and len(publish) == 1
    await manager.async_stop_pairing()
    permit.clear(); publish.clear()
    await manager.async_start_pairing([NETWORK_Z2M])
    assert not permit and len(publish) == 1
    await manager.async_stop_pairing()


async def test_seconds_are_clamped_to_what_zigbee_allows(hass: HomeAssistant, zha) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    await manager.async_start_pairing(seconds=9999)
    assert permit[0].data["duration"] == 254
    await manager.async_stop_pairing()


async def test_no_network_means_a_clear_error_not_a_silent_nothing(hass: HomeAssistant) -> None:
    manager = (await _setup(hass)).runtime_data
    with pytest.raises(HomeAssistantError, match="No Zigbee network"):
        await manager.async_start_pairing()
    with pytest.raises(HomeAssistantError):
        await manager.async_start_pairing([NETWORK_ZHA])  # asked for a network that isn't there


async def test_one_network_failing_does_not_stop_the_other(hass: HomeAssistant, zha, z2m) -> None:
    async def boom(call):
        raise HomeAssistantError("radio unplugged")

    hass.services.async_register("zha", "permit", boom)
    publish = async_mock_service(hass, "mqtt", "publish")
    manager = (await _setup(hass)).runtime_data
    session = await manager.async_start_pairing()
    assert session.networks == [NETWORK_Z2M] and len(publish) == 1
    await manager.async_stop_pairing()


async def test_all_networks_failing_raises_with_the_reason(hass: HomeAssistant, zha) -> None:
    async def boom(call):
        raise HomeAssistantError("radio unplugged")

    hass.services.async_register("zha", "permit", boom)
    manager = (await _setup(hass)).runtime_data
    with pytest.raises(HomeAssistantError, match="radio unplugged"):
        await manager.async_start_pairing()
    assert manager.pairing is None


async def test_window_closes_by_itself_and_restarting_replaces_it(hass: HomeAssistant, zha) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    await manager.async_start_pairing(seconds=60)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert manager.pairing is None
    await manager.async_start_pairing(seconds=60)
    first = manager.pairing
    await manager.async_start_pairing(seconds=60)
    assert manager.pairing is not first and [c.data["duration"] for c in permit] == [60, 60, 0, 60]


# ───────────────────────── a device joins ─────────────────────────


async def test_a_joining_device_is_identified_announced_and_offered_for_linking(hass: HomeAssistant, zha) -> None:
    async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    fired = []
    hass.bus.async_listen(EVENT_DEVICE_PAIRED, lambda e: fired.append(e.data))
    with patch("custom_components.tradfri_control.runtime.persistent_notification.async_create") as notify:
        await manager.async_start_pairing()
        waiter = hass.async_create_background_task(manager.async_wait_for_device(), "test waiter")
        # ZHA creates the device the moment it joins, before it has said what it is...
        device = _device(hass, zha, "00:0b:57:ff:fe:11:22:33", name="0x1234")
        await hass.async_block_till_done()
        assert not fired and not waiter.done(), "nothing to announce until we know what it is"
        # ...then the interview fills in the details.
        dr.async_get(hass).async_update_device(device.id, manufacturer="IKEA of Sweden", model="SYMFONISK sound remote gen2", name="Desk remote")
        await hass.async_block_till_done()
        assert await waiter == device.id
    assert [(f["name"], f["recognized"]) for f in fired] == [("Desk remote", "E2123")]
    message = notify.call_args.args[1]
    assert "Desk remote" in message and "Link a button to an entity" in message

    dr.async_get(hass).async_update_device(device.id, sw_version="1.0.35")  # more updates must not announce it again
    await hass.async_block_till_done()
    assert len(fired) == 1


async def test_a_device_that_never_identifies_is_still_reported(hass: HomeAssistant, zha) -> None:
    async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    fired = []
    hass.bus.async_listen(EVENT_DEVICE_PAIRED, lambda e: fired.append(e.data))
    with patch("custom_components.tradfri_control.runtime.persistent_notification.async_create") as notify:
        await manager.async_start_pairing()
        _device(hass, zha, "00:99", name="0xmystery")
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=IDENTIFY_GRACE_S + 1))
        await hass.async_block_till_done()
    assert [f["recognized"] for f in fired] == [None] and notify.called
    assert "0xmystery" in notify.call_args.args[1]


async def test_non_ikea_devices_are_announced_but_not_offered_for_linking(hass: HomeAssistant, zha) -> None:
    async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    with patch("custom_components.tradfri_control.runtime.persistent_notification.async_create") as notify:
        await manager.async_start_pairing()
        _device(hass, zha, "00:77", name="Door sensor", manufacturer="Aqara", model="Door sensor")
        await hass.async_block_till_done()
    assert "Link a button" not in notify.call_args.args[1]


async def test_devices_are_ignored_when_pairing_is_closed_or_on_another_network(hass: HomeAssistant, zha, z2m) -> None:
    async_mock_service(hass, "zha", "permit")
    async_mock_service(hass, "mqtt", "publish")
    manager = (await _setup(hass)).runtime_data
    fired = []
    hass.bus.async_listen(EVENT_DEVICE_PAIRED, lambda e: fired.append(e.data))
    _device(hass, zha, "00:01", name="Before", manufacturer="IKEA of Sweden", model="TRADFRI remote control")
    await hass.async_block_till_done()
    assert not fired, "no pairing window open"
    await manager.async_start_pairing([NETWORK_ZHA])
    mqtt = hass.config_entries.async_entries("mqtt")[0]
    _device(hass, mqtt, "zigbee2mqtt_0xnew", name="Z2M new", manufacturer="IKEA", model="TRADFRI remote control")
    await hass.async_block_till_done()
    assert not fired, "only the network that was opened counts"
    await manager.async_stop_pairing()


async def test_waiting_ends_with_none_when_the_window_closes(hass: HomeAssistant, zha) -> None:
    async_mock_service(hass, "zha", "permit")
    manager = (await _setup(hass)).runtime_data
    await manager.async_start_pairing(seconds=30)
    waiter = hass.async_create_background_task(manager.async_wait_for_device(), "test waiter")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert await waiter is None
    assert await manager.async_wait_for_device() is None


# ───────────────────────── the switch and the services ─────────────────────────


async def test_pairing_switch(hass: HomeAssistant, zha) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    await _setup(hass)
    assert hass.states.get(SWITCH).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    state = hass.states.get(SWITCH)
    assert state.state == "on" and state.attributes["networks"] == ["zha"] and "ends_at" in state.attributes
    assert permit[0].data == {"duration": 120}
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "off" and permit[-1].data == {"duration": 0}


async def test_pairing_switch_is_unavailable_without_a_zigbee_network(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get(SWITCH).state == "unavailable"


async def test_switch_turns_off_when_the_window_expires(hass: HomeAssistant, zha) -> None:
    async_mock_service(hass, "zha", "permit")
    await _setup(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=121))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"


async def test_pair_and_stop_services(hass: HomeAssistant, zha, z2m) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    publish = async_mock_service(hass, "mqtt", "publish")
    manager = (await _setup(hass)).runtime_data
    await hass.services.async_call(DOMAIN, "pair", {"duration": 45, "network": "z2m"}, blocking=True)
    assert not permit and json.loads(publish[0].data["payload"]) == {"time": 45}
    await hass.services.async_call(DOMAIN, "stop_pairing", {}, blocking=True)
    assert manager.pairing is None
    await hass.services.async_call(DOMAIN, "pair", {}, blocking=True)
    assert permit[0].data == {"duration": 120}
    for bad in ({"duration": 5}, {"duration": 500}, {"network": "bluetooth"}):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(DOMAIN, "pair", bad, blocking=True)
    await manager.async_stop_pairing()


async def test_services_say_so_when_the_integration_is_not_set_up(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError, match="not set up"):
        await hass.services.async_call(DOMAIN, "pair", {}, blocking=True)


async def test_unloading_closes_an_open_pairing_window(hass: HomeAssistant, zha) -> None:
    permit = async_mock_service(hass, "zha", "permit")
    entry = await _setup(hass)
    await entry.runtime_data.async_start_pairing()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert permit[-1].data == {"duration": 0}
