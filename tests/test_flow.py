"""The set-up and options flows: this is what a user clicks through in the UI."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from custom_components.tradfri_control.const import CONF_LINKS, DOMAIN

IEEE = "00:0b:57:ff:fe:aa:bb:cc"


def _remote(hass: HomeAssistant, name: str = "Desk remote", model: str = "SYMFONISK sound remote gen2", ident: str = IEEE):
    zha = MockConfigEntry(domain="zha", title="ZHA")
    zha.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=zha.entry_id, identifiers={("zha", ident)}, manufacturer="IKEA of Sweden", model=model, name=name
    )


async def _entry(hass: HomeAssistant, links=None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="TRADFRI Control", data={}, options={CONF_LINKS: links or []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_flow_creates_the_entry_with_no_input(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {CONF_LINKS: []}


async def test_only_one_instance_can_be_set_up(hass: HomeAssistant) -> None:
    await _entry(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "single_instance_allowed"


async def test_add_a_link_end_to_end_and_it_works(hass: HomeAssistant) -> None:
    remote = _remote(hass)
    hass.states.async_set("switch.coffee", "off")
    entry = await _entry(hass)
    calls = async_mock_service(hass, "switch", "toggle")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_link"})
    assert result["step_id"] == "add_link"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"device_id": remote.id})
    assert result["step_id"] == "link_details" and result["description_placeholders"] == {"device": "Desk remote"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"button": "toggle", "entity_id": "switch.coffee", "action": "toggle", "step": 15, "repeat": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()  # the entry reloads so the new link is live

    [stored] = entry.options[CONF_LINKS]
    assert (stored["device_id"], stored["button"], stored["entity_id"], stored["action"]) == (remote.id, "toggle", "switch.coffee", "toggle")

    hass.bus.async_fire("zha_event", {"device_ieee": IEEE, "device_id": remote.id, "endpoint_id": 1, "cluster_id": 6, "command": "toggle", "args": [], "params": {}})
    await hass.async_block_till_done()
    assert len(calls) == 1, "the link created in the UI must take effect without restarting"


async def test_the_button_list_belongs_to_the_chosen_remote(hass: HomeAssistant) -> None:
    sym = _remote(hass)
    entry = await _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_link"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"device_id": sym.id})
    options = result["data_schema"].schema["button"].config["options"]
    assert "volume_up" in options and "dots_1_initial_press" in options and "arrow_left_click" not in options


async def test_a_nonsensical_action_is_rejected_with_an_error_and_nothing_is_saved(hass: HomeAssistant) -> None:
    remote = _remote(hass)
    hass.states.async_set("switch.coffee", "off")
    entry = await _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_link"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"device_id": remote.id})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"button": "toggle", "entity_id": "switch.coffee", "action": "brightness_up", "step": 15, "repeat": False}
    )
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"action": "invalid_action_for_entity"}
    assert entry.options[CONF_LINKS] == []


async def test_adding_a_second_link_keeps_the_first(hass: HomeAssistant) -> None:
    remote = _remote(hass)
    first = {"id": "one", "device_id": remote.id, "button": "toggle", "entity_id": "switch.a", "action": "toggle", "step": 15, "repeat": False}
    entry = await _entry(hass, [first])
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_link"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"device_id": remote.id})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"button": "volume_up", "entity_id": "light.b", "action": "brightness_up", "step": 10, "repeat": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [l["id"] for l in entry.options[CONF_LINKS]][0] == "one" and len(entry.options[CONF_LINKS]) == 2
    assert entry.options[CONF_LINKS][1]["repeat"] is True


async def test_adding_aborts_helpfully_when_no_remote_is_found(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_link"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_devices"


async def test_remove_links(hass: HomeAssistant) -> None:
    remote = _remote(hass)
    links = [
        {"id": "keep", "device_id": remote.id, "button": "toggle", "entity_id": "switch.a", "action": "toggle", "step": 15, "repeat": False},
        {"id": "drop", "device_id": remote.id, "button": "volume_up", "entity_id": "light.b", "action": "brightness_up", "step": 15, "repeat": False},
    ]
    entry = await _entry(hass, links)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_links"})
    assert result["step_id"] == "remove_links"
    labels = [o["label"] for o in result["data_schema"].schema["links"].config["options"]]
    assert any("Desk remote" in l and "volume_up" in l for l in labels)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"links": ["drop"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [l["id"] for l in entry.options[CONF_LINKS]] == ["keep"]


async def test_remove_aborts_when_there_is_nothing_to_remove(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_links"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_links"
