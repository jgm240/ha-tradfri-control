"""Set-up and the options flow where buttons are linked to entities."""

from __future__ import annotations

from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_LINKS, DOMAIN
from .links import ACTIONS, DEFAULT_STEP, TARGET_DOMAINS, Link
from .recognition import find_devices
from .runtime import parse_links


class TradfriControlConfigFlow(ConfigFlow, domain=DOMAIN):
    """Nothing to enter: devices come from the Zigbee integration already in Home Assistant."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="TRADFRI Control", data={}, options={CONF_LINKS: []})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OptionsFlow:
        return TradfriOptionsFlow()


class TradfriOptionsFlow(OptionsFlow):
    """Add or remove links between remote buttons and entities."""

    def __init__(self) -> None:
        self._device_id: str | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["add_link", "remove_links"])

    # ───────────── add ─────────────

    async def async_step_add_link(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        devices = find_devices(self.hass)
        if not devices:
            return self.async_abort(reason="no_devices")
        if user_input is not None and user_input["device_id"] in devices:
            self._device_id = user_input["device_id"]
            return await self.async_step_link_details()
        options = [
            SelectOptionDict(value=d.device_id, label=f"{d.name} ({d.model.name})")
            for d in sorted(devices.values(), key=lambda d: d.name.lower())
        ]
        schema = vol.Schema(
            {vol.Required("device_id"): SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))}
        )
        return self.async_show_form(step_id="add_link", data_schema=schema)

    async def async_step_link_details(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        rec = find_devices(self.hass).get(self._device_id or "")
        if rec is None:
            return self.async_abort(reason="no_devices")
        errors: dict[str, str] = {}
        if user_input is not None:
            link = Link(
                id=uuid.uuid4().hex[:8],
                device_id=rec.device_id,
                button=user_input["button"],
                entity_id=user_input["entity_id"],
                action=user_input["action"],
                step=int(user_input.get("step", DEFAULT_STEP)),
                repeat=bool(user_input.get("repeat", False)),
            )
            if not link.valid():
                errors["action"] = "invalid_action_for_entity"
            else:
                links = [*(l.as_dict() for l in parse_links(self.config_entry.options)), link.as_dict()]
                return self.async_create_entry(data={**self.config_entry.options, CONF_LINKS: links})

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required("button", default=defaults.get("button", rec.model.buttons[0])): SelectSelector(
                    SelectSelectorConfig(options=list(rec.model.buttons), mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required("entity_id", default=defaults.get("entity_id", vol.UNDEFINED)): EntitySelector(
                    EntitySelectorConfig(domain=list(TARGET_DOMAINS))
                ),
                vol.Required("action", default=defaults.get("action", "toggle")): SelectSelector(
                    SelectSelectorConfig(options=list(ACTIONS), mode=SelectSelectorMode.DROPDOWN, translation_key="action")
                ),
                vol.Optional("step", default=defaults.get("step", DEFAULT_STEP)): NumberSelector(
                    NumberSelectorConfig(min=1, max=100, step=1, mode=NumberSelectorMode.SLIDER, unit_of_measurement="%")
                ),
                vol.Optional("repeat", default=defaults.get("repeat", False)): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="link_details", data_schema=schema, errors=errors, description_placeholders={"device": rec.name}
        )

    # ───────────── remove ─────────────

    async def async_step_remove_links(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        links = parse_links(self.config_entry.options)
        if not links:
            return self.async_abort(reason="no_links")
        if user_input is not None:
            drop = set(user_input["links"])
            kept = [l.as_dict() for l in links if l.id not in drop]
            return self.async_create_entry(data={**self.config_entry.options, CONF_LINKS: kept})
        devices = find_devices(self.hass)
        options = [
            SelectOptionDict(
                value=l.id,
                label=f"{devices[l.device_id].name if l.device_id in devices else 'Unknown remote'}: {l.button} → {l.action} {l.entity_id}",
            )
            for l in links
        ]
        schema = vol.Schema(
            {vol.Required("links", default=[]): SelectSelector(SelectSelectorConfig(options=options, multiple=True))}
        )
        return self.async_show_form(step_id="remove_links", data_schema=schema)
