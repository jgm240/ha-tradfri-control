"""Set-up and the options flow where buttons are linked to entities."""

from __future__ import annotations

import asyncio
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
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

from .const import CONF_LINKS, DEFAULT_PAIRING_SECONDS, DOMAIN, MAX_PAIRING_SECONDS
from .links import ACTIONS, DEFAULT_STEP, TARGET_DOMAINS, Link
from .pairing import NETWORK_NAMES, available_networks, zigbee_devices
from .recognition import find_devices
from .runtime import parse_links


PAIRING_INSTRUCTIONS = (
    "Put the device in pairing mode, close to your Zigbee coordinator. Typical methods: "
    "**remotes and buttons**: press the small pairing button 4 times quickly (the LED flashes red); "
    "**bulbs**: switch the power off and on 6 times; **outlets**: hold the pairing button for about 5 seconds. "
    "Battery remotes fall asleep within seconds, so keep tapping a normal button on them until this page moves on."
)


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
        self._task: asyncio.Task[str | None] | None = None
        self._found_device: str | None = None
        self._pairing_open = False

    @property
    def _manager(self):
        return self.config_entry.runtime_data

    @callback
    def async_remove(self) -> None:
        """The dialog was closed: don't leave the network open for new devices."""
        if self._task is not None:
            self._task.cancel()
        if self._pairing_open:
            self.hass.async_create_task(self._manager.async_stop_pairing())

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init", menu_options=["pair_device", "zigbee_devices", "add_link", "remove_links"]
        )

    # ───────────── see Zigbee devices ─────────────

    async def async_step_zigbee_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=dict(self.config_entry.options))
        recognized = find_devices(self.hass)
        networks = available_networks(self.hass)
        lines = []
        for d in zigbee_devices(self.hass):
            what = f"{d.manufacturer} {d.model}".strip() or "unknown model"
            tag = f" ✅ {recognized[d.device_id].model.name}" if d.device_id in recognized else ""
            lines.append(f"- **{d.name}**: {what} · {NETWORK_NAMES[d.network]}{tag}")
        return self.async_show_form(
            step_id="zigbee_devices",
            data_schema=vol.Schema({}),
            description_placeholders={
                "networks": ", ".join(NETWORK_NAMES[n] for n in networks) or "none found",
                "devices": "\n".join(lines) or "No Zigbee devices found yet.",
                "count": str(len(lines)),
            },
        )

    # ───────────── pair a new device ─────────────

    async def async_step_pair_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        networks = available_networks(self.hass)
        if not networks:
            return self.async_abort(reason="no_zigbee_network")
        errors: dict[str, str] = {}
        placeholders = {"instructions": PAIRING_INSTRUCTIONS, "error": ""}
        if user_input is not None:
            choice = user_input.get("network", "all")
            chosen = networks if choice == "all" else [choice]
            try:
                await self._manager.async_start_pairing(chosen, int(user_input.get("duration", DEFAULT_PAIRING_SECONDS)))
            except HomeAssistantError as err:
                errors["base"] = "pairing_failed"
                placeholders["error"] = str(err)
            else:
                self._pairing_open = True
                return await self.async_step_pairing()
        fields: dict[Any, Any] = {}
        if len(networks) > 1:
            fields[vol.Required("network", default="all")] = SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value="all", label="All networks"), *(SelectOptionDict(value=n, label=NETWORK_NAMES[n]) for n in networks)],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        fields[vol.Required("duration", default=DEFAULT_PAIRING_SECONDS)] = NumberSelector(
            NumberSelectorConfig(min=30, max=MAX_PAIRING_SECONDS, step=1, mode=NumberSelectorMode.SLIDER, unit_of_measurement="s")
        )
        return self.async_show_form(
            step_id="pair_device", data_schema=vol.Schema(fields), errors=errors, description_placeholders=placeholders
        )

    async def async_step_pairing(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._task is None:
            self._task = self.hass.async_create_background_task(self._manager.async_wait_for_device(), "tradfri_control wait for device")
        if not self._task.done():
            return self.async_show_progress(
                step_id="pairing",
                progress_action="waiting_for_device",
                progress_task=self._task,
                description_placeholders={"instructions": PAIRING_INSTRUCTIONS},
            )
        try:
            self._found_device = self._task.result()
        except asyncio.CancelledError:
            self._found_device = None
        self._task = None
        return self.async_show_progress_done(next_step_id="paired" if self._found_device else "pair_timeout")

    async def async_step_paired(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        recognized = find_devices(self.hass).get(self._found_device or "")
        device = next((d for d in zigbee_devices(self.hass) if d.device_id == self._found_device), None)
        options = ["pair_device", "finish"]
        if recognized is not None:
            options.insert(0, "link_new_device")
        return self.async_show_menu(
            step_id="paired",
            menu_options=options,
            description_placeholders={
                "name": device.name if device else "The new device",
                "what": recognized.model.name if recognized else (f"{device.manufacturer} {device.model}".strip() if device else ""),
            },
        )

    async def async_step_pair_timeout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._pairing_open = False
        return self.async_show_menu(step_id="pair_timeout", menu_options=["pair_device", "finish"])

    async def async_step_link_new_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self._stop_pairing()
        self._device_id = self._found_device
        return await self.async_step_link_details()

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self._stop_pairing()
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def _stop_pairing(self) -> None:
        if self._pairing_open:
            self._pairing_open = False
            await self._manager.async_stop_pairing()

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
