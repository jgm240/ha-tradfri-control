"""The guided pairing experience in the options flow (Configure → Pair a new Zigbee device)."""

from __future__ import annotations

from datetime import timedelta
import json
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.tradfri_control.const import CONF_LINKS, DOMAIN


@pytest.fixture(autouse=True)
async def _release_fake_entries(hass: HomeAssistant):
    yield
    for entry in hass.config_entries.async_entries():
        if entry.domain in ("zha", "mqtt") and entry.state is ConfigEntryState.LOADED:
            entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


def _loaded(hass: HomeAssistant, domain: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=domain, title=domain, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


def _device(hass, entry, ident, *, domain=None, **kw):
    return dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(domain or entry.domain, ident)}, **kw)


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="TRADFRI Control", data={}, options={CONF_LINKS: []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _menu(hass, entry, choice):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": choice})


async def _until_done(hass: HomeAssistant, result):
    """Let the progress task finish and move past the 'progress done' marker to the next real step."""
    await hass.async_block_till_done()
    for _ in range(3):
        result = await hass.config_entries.options.async_configure(result["flow_id"])
        if result["type"] is not FlowResultType.SHOW_PROGRESS_DONE and result["type"] is not FlowResultType.SHOW_PROGRESS:
            return result
        await hass.async_block_till_done()
    return result


# ───────────────────────── seeing devices ─────────────────────────


async def test_the_device_list_shows_zigbee_devices_and_marks_linkable_remotes(hass: HomeAssistant) -> None:
    zha = _loaded(hass, "zha")
    _device(hass, zha, "00:aa", name="Desk remote", manufacturer="IKEA of Sweden", model="SYMFONISK sound remote gen2")
    _device(hass, zha, "00:bb", name="Hall sensor", manufacturer="Aqara", model="Motion sensor")
    entry = await _setup(hass)
    result = await _menu(hass, entry, "zigbee_devices")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zigbee_devices"
    text = result["description_placeholders"]["devices"]
    assert "**Desk remote**: IKEA of Sweden SYMFONISK sound remote gen2 · ZHA ✅ SYMFONISK sound remote, gen 2" in text
    assert "**Hall sensor**: Aqara Motion sensor · ZHA" in text and "Hall sensor**: Aqara Motion sensor · ZHA ✅" not in text
    assert result["description_placeholders"]["count"] == "2" and result["description_placeholders"]["networks"] == "ZHA"
    done = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert done["type"] is FlowResultType.CREATE_ENTRY and entry.options[CONF_LINKS] == []


async def test_the_device_list_says_so_when_there_is_nothing(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _menu(hass, entry, "zigbee_devices")
    assert "No Zigbee devices found yet." in result["description_placeholders"]["devices"]
    assert result["description_placeholders"]["networks"] == "none found"


# ───────────────────────── pairing ─────────────────────────


async def test_pairing_aborts_clearly_without_a_zigbee_network(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_zigbee_network"


async def test_pair_a_remote_and_link_its_buttons_in_one_go(hass: HomeAssistant) -> None:
    zha = _loaded(hass, "zha")
    permit = async_mock_service(hass, "zha", "permit")
    hass.states.async_set("switch.coffee", "off")
    entry = await _setup(hass)

    result = await _menu(hass, entry, "pair_device")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "pair_device"
    assert "network" not in result["data_schema"].schema, "with one network there is nothing to choose"
    assert "pairing button 4 times" in result["description_placeholders"]["instructions"]

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"duration": 60})
    assert result["type"] is FlowResultType.SHOW_PROGRESS and result["progress_action"] == "waiting_for_device"
    assert permit[0].data == {"duration": 60}

    # The remote joins, then tells us what it is.
    joined = _device(hass, zha, "00:0b:57:ff:fe:11:22:33", name="0x4321")
    dr.async_get(hass).async_update_device(joined.id, manufacturer="IKEA of Sweden", model="SYMFONISK sound remote gen2", name="New remote")
    result = await _until_done(hass, result)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "paired"
    assert result["menu_options"] == ["link_new_device", "pair_device", "finish"]
    assert result["description_placeholders"] == {"name": "New remote", "what": "SYMFONISK sound remote, gen 2"}

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "link_new_device"})
    assert result["step_id"] == "link_details" and result["description_placeholders"] == {"device": "New remote"}
    assert permit[-1].data == {"duration": 0}, "pairing is closed as soon as the user moves on"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"button": "toggle", "entity_id": "switch.coffee", "action": "toggle", "step": 15, "repeat": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [(l["device_id"], l["button"]) for l in entry.options[CONF_LINKS]] == [(joined.id, "toggle")]
    assert entry.runtime_data.pairing is None


async def test_a_non_remote_can_be_paired_but_is_not_offered_for_linking(hass: HomeAssistant) -> None:
    zha = _loaded(hass, "zha")
    async_mock_service(hass, "zha", "permit")
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"duration": 60})
    _device(hass, zha, "00:cc", name="Door sensor", manufacturer="Aqara", model="Door sensor")
    result = await _until_done(hass, result)
    assert result["step_id"] == "paired" and result["menu_options"] == ["pair_device", "finish"]
    done = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert done["type"] is FlowResultType.CREATE_ENTRY and entry.runtime_data.pairing is None


async def test_nothing_joining_ends_in_a_helpful_retry_menu(hass: HomeAssistant) -> None:
    _loaded(hass, "zha")
    permit = async_mock_service(hass, "zha", "permit")
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"duration": 30})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    result = await _until_done(hass, result)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "pair_timeout"
    assert result["menu_options"] == ["pair_device", "finish"]
    again = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "pair_device"})
    assert again["step_id"] == "pair_device", "retry goes back to the form"
    assert len(permit) == 1


async def test_closing_the_dialog_while_waiting_closes_pairing(hass: HomeAssistant) -> None:
    _loaded(hass, "zha")
    permit = async_mock_service(hass, "zha", "permit")
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"duration": 120})
    assert entry.runtime_data.pairing is not None
    hass.config_entries.options.async_abort(result["flow_id"])
    await hass.async_block_till_done()
    assert entry.runtime_data.pairing is None, "an abandoned dialog must not leave the network open"
    assert permit[-1].data == {"duration": 0}


async def test_a_failure_to_open_pairing_is_shown_and_can_be_retried(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import HomeAssistantError

    _loaded(hass, "zha")

    async def boom(call):
        raise HomeAssistantError("coordinator not responding")

    hass.services.async_register("zha", "permit", boom)
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"duration": 60})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "pairing_failed"}
    assert "coordinator not responding" in result["description_placeholders"]["error"]
    assert entry.runtime_data.pairing is None


async def test_with_two_networks_you_can_pick_one(hass: HomeAssistant) -> None:
    _loaded(hass, "zha")
    mqtt = _loaded(hass, "mqtt")
    _device(hass, mqtt, "zigbee2mqtt_0x1", name="Existing Z2M lamp", manufacturer="IKEA", model="TRADFRI bulb")
    permit = async_mock_service(hass, "zha", "permit")
    publish = async_mock_service(hass, "mqtt", "publish")
    entry = await _setup(hass)
    result = await _menu(hass, entry, "pair_device")
    options = [o["value"] for o in result["data_schema"].schema["network"].config["options"]]
    assert options == ["all", "zha", "z2m"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"network": "z2m", "duration": 45})
    assert not permit and json.loads(publish[0].data["payload"]) == {"time": 45}
    hass.config_entries.options.async_abort(result["flow_id"])
    await hass.async_block_till_done()
