"""Listens for button presses from recognised IKEA devices and runs their links."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import timedelta
import logging
from time import monotonic
from typing import Any

from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import (
    CONF_LINKS,
    DEFAULT_PAIRING_SECONDS,
    DOMAIN,
    DUPLICATE_WINDOW_S,
    EVENT_BUTTON,
    EVENT_DEVICE_PAIRED,
    IDENTIFY_GRACE_S,
    SIGNAL_PAIRING,
    REPEAT_INTERVAL_S,
    REPEAT_MAX_S,
    SIGNAL_BUTTON,
    UNRECOGNIZED,
    ZHA_EVENT,
)
from .links import Link, build_call, can_repeat
from .normalize import is_stop, normalize_action_state, normalize_zha
from .pairing import NETWORK_NAMES, async_permit_join, available_networks, network_of
from .models import match_model
from .recognition import SOURCE_ZHA, Recognized, find_devices

_LOGGER = logging.getLogger(__name__)


def parse_links(options: Mapping[str, Any]) -> list[Link]:
    """Links from config entry options; malformed ones are dropped individually."""
    out: list[Link] = []
    for raw in options.get(CONF_LINKS, []) or []:
        link = Link.from_dict(raw) if isinstance(raw, dict) else None
        if link is not None and link.valid():
            out.append(link)
        else:
            _LOGGER.warning("Ignoring an invalid TRADFRI Control link: %s", raw)
    return out


@dataclass
class PairingSession:
    """An open pairing window."""

    networks: list[str]
    seconds: int
    ends_at: datetime
    joined: list[str] = field(default_factory=list)  # device registry ids that appeared while open
    announced: set[str] = field(default_factory=set)
    result: "asyncio.Future[str | None]" = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    cancel_timer: Callable[[], None] | None = None
    grace_timers: dict[str, Callable[[], None]] = field(default_factory=dict)


class Manager:
    """Owns recognition, event listeners and link execution for one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.links: list[Link] = parse_links(entry.options)
        self.devices: dict[str, Recognized] = {}
        self._unsubscribers: list[Callable[[], None]] = []
        self._state_unsub: Callable[[], None] | None = None
        self._watched: dict[str, str] = {}  # entity_id of a Zigbee2MQTT action entity → device registry id
        self._last_press: dict[tuple[str, str], float] = {}
        self._repeaters: dict[str, tuple[str, asyncio.Task[None], list[float]]] = {}  # link id → (device id, task, [deadline])
        self._add_entities: AddEntitiesCallback | None = None
        self._entity_devices: set[str] = set()
        self._logged_unknown: set[tuple[str, str]] = set()
        self.pairing: PairingSession | None = None

    # ───────────────────────── lifecycle ─────────────────────────

    async def async_start(self) -> None:
        self.async_rescan()
        self._unsubscribers.append(self.hass.bus.async_listen(ZHA_EVENT, self._on_zha_event))
        self._unsubscribers.append(self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_registry_update))
        self._unsubscribers.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update))

    async def async_stop(self) -> None:
        await self.async_stop_pairing()
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()
        if self._state_unsub:
            self._state_unsub()
            self._state_unsub = None
        for _, task, _ in list(self._repeaters.values()):
            task.cancel()
        self._repeaters.clear()

    # ───────────────────────── recognition ─────────────────────────

    @callback
    def _on_registry_update(self, event: Event) -> None:
        self.async_rescan()
        if self.pairing is not None and event.event_type == dr.EVENT_DEVICE_REGISTRY_UPDATED:
            self._check_joined(event.data)

    @callback
    def async_rescan(self) -> None:
        """Re-read the device registry, start watching new devices, and create entities for them."""
        self.devices = find_devices(self.hass)
        self._watch_action_entities()
        self._entity_devices &= set(self.devices)  # forget devices that are gone
        self._create_entities()

    def register_entity_adder(self, add_entities: AddEntitiesCallback) -> None:
        self._add_entities = add_entities
        self._create_entities()

    @callback
    def _create_entities(self) -> None:
        if self._add_entities is None:
            return
        from .event import TradfriButtonEvent  # local import: the platform imports this module

        new = [d for d in self.devices.values() if d.device_id not in self._entity_devices]
        if new:
            self._entity_devices.update(d.device_id for d in new)
            self._add_entities([TradfriButtonEvent(d) for d in new])

    @callback
    def _watch_action_entities(self) -> None:
        """Zigbee2MQTT exposes presses as `event` entities (or an `_action` sensor); watch those for its devices."""
        registry = er.async_get(self.hass)
        watched: dict[str, str] = {}
        for rec in self.devices.values():
            if rec.source == SOURCE_ZHA:
                continue
            for entry in er.async_entries_for_device(registry, rec.device_id):
                if entry.domain == "event" or (entry.domain == "sensor" and entry.entity_id.endswith("_action")):
                    watched[entry.entity_id] = rec.device_id
        if watched == self._watched:
            return
        self._watched = watched
        if self._state_unsub:
            self._state_unsub()
            self._state_unsub = None
        if watched:
            self._state_unsub = async_track_state_change_event(self.hass, list(watched), self._on_state_change)

    # ───────────────────────── pairing ─────────────────────────

    async def async_start_pairing(self, networks: list[str] | None = None, seconds: int = DEFAULT_PAIRING_SECONDS) -> PairingSession:
        """Open the pairing window on the given networks (default: every available one)."""
        available = available_networks(self.hass)
        chosen = [n for n in (networks or available) if n in available]
        if not chosen:
            raise HomeAssistantError("No Zigbee network is available. Set up ZHA or Zigbee2MQTT first.")
        if self.pairing is not None:
            await self.async_stop_pairing()
        opened: list[str] = []
        errors: list[str] = []
        for network in chosen:
            try:
                await async_permit_join(self.hass, network, seconds)
                opened.append(network)
            except HomeAssistantError as err:
                errors.append(f"{NETWORK_NAMES.get(network, network)}: {err}")
        if not opened:
            raise HomeAssistantError("Could not open pairing mode. " + "; ".join(errors))
        if errors:
            _LOGGER.warning("Pairing mode is open, but not everywhere: %s", "; ".join(errors))
        session = PairingSession(networks=opened, seconds=seconds, ends_at=dt_util.utcnow() + timedelta(seconds=seconds))
        session.cancel_timer = async_call_later(self.hass, seconds, self._pairing_expired)
        self.pairing = session
        async_dispatcher_send(self.hass, SIGNAL_PAIRING)
        return session

    async def async_stop_pairing(self) -> None:
        """Close the pairing window now."""
        session = self.pairing
        if session is None:
            return
        self._end_session(session)
        for network in session.networks:
            try:
                await async_permit_join(self.hass, network, 0)
            except HomeAssistantError as err:
                _LOGGER.debug("Could not close pairing on %s: %s", network, err)

    @callback
    def _pairing_expired(self, _now: datetime) -> None:
        if self.pairing is not None:
            self.pairing.cancel_timer = None  # it has just fired
            self._end_session(self.pairing)

    @callback
    def _end_session(self, session: PairingSession) -> None:
        if session.cancel_timer:
            session.cancel_timer()
            session.cancel_timer = None
        for cancel in session.grace_timers.values():
            cancel()
        session.grace_timers.clear()
        if not session.result.done():
            session.result.set_result(None)
        if self.pairing is session:
            self.pairing = None
        async_dispatcher_send(self.hass, SIGNAL_PAIRING)

    async def async_wait_for_device(self) -> str | None:
        """Wait until a device joins and identifies itself (device registry id), or the window closes (None)."""
        session = self.pairing
        if session is None:
            return None
        return await asyncio.shield(session.result)

    @callback
    def _check_joined(self, data: Mapping[str, Any]) -> None:
        """A device registry change while pairing is open: is it a newly joined Zigbee device?"""
        session = self.pairing
        device_id = data.get("device_id")
        if session is None or not device_id:
            return
        device = dr.async_get(self.hass).async_get(device_id)
        if device is None or network_of(device.identifiers) not in session.networks:
            return
        if data.get("action") == "create" and device_id not in session.joined:
            session.joined.append(device_id)
            # It will tell us its model in a moment; if it never does, report it anyway.
            # Must be a @callback: an undecorated callable would be run in a worker thread, where firing events is not allowed.
            session.grace_timers[device_id] = async_call_later(
                self.hass, IDENTIFY_GRACE_S, callback(lambda _now, d=device_id: self._announce(d))
            )
            async_dispatcher_send(self.hass, SIGNAL_PAIRING)
        if device_id in session.joined and (device.manufacturer or device.model):
            self._announce(device_id)

    @callback
    def _announce(self, device_id: str) -> None:
        """Tell the user (and automations) that a device joined. Once per device per pairing window."""
        session = self.pairing
        device = dr.async_get(self.hass).async_get(device_id)
        if session is None or device is None or device_id in session.announced:
            return
        session.announced.add(device_id)
        if (cancel := session.grace_timers.pop(device_id, None)) is not None:
            cancel()
        model = match_model(device.manufacturer, device.model, device.model_id)
        name = device.name_by_user or device.name or "New Zigbee device"
        self.hass.bus.async_fire(
            EVENT_DEVICE_PAIRED,
            {"device_id": device_id, "name": name, "manufacturer": device.manufacturer, "model": device.model, "recognized": model.key if model else None},
        )
        hint = (
            f"It is a {model.name}. Open **TRADFRI Control → Configure → Link a button to an entity** to use its buttons."
            if model
            else "Rename it and add it to an area in **Settings → Devices & services → Devices**."
        )
        persistent_notification.async_create(
            self.hass,
            f"**{name}** ({device.manufacturer or 'unknown maker'} {device.model or 'unknown model'}) joined your Zigbee network. {hint}",
            title="New Zigbee device",
            notification_id=f"{DOMAIN}_paired_{device_id}",
        )
        if not session.result.done():
            session.result.set_result(device_id)
        async_dispatcher_send(self.hass, SIGNAL_PAIRING)

    # ───────────────────────── incoming presses ─────────────────────────

    @callback
    def _on_zha_event(self, event: Event) -> None:
        data = event.data
        if "command" not in data:  # e.g. device_offline notices
            return
        rec = self.devices.get(data.get("device_id", "")) or self._by_zha_ieee(data.get("device_ieee"))
        if rec is None:
            return
        action = normalize_zha(rec.model, data)
        if action is None:
            key = (rec.device_id, f"{data.get('cluster_id')}:{data.get('command')}")
            if key not in self._logged_unknown:
                self._logged_unknown.add(key)
                _LOGGER.info(
                    "Unrecognised button event from %s (%s): %s. It is reported as '%s'; please report it so it can be added.",
                    rec.name, rec.model.key, dict(data), UNRECOGNIZED,
                )
            self._dispatch(rec, UNRECOGNIZED, {"raw": _jsonable(data)})
            return
        self._dispatch(rec, action, {})

    def _by_zha_ieee(self, ieee: str | None) -> Recognized | None:
        if not ieee:
            return None
        for rec in self.devices.values():
            if ("zha", str(ieee)) in rec.identifiers:
                return rec
        return None

    @callback
    def _on_state_change(self, event: Event) -> None:
        new = event.data.get("new_state")
        device_id = self._watched.get(event.data["entity_id"])
        rec = self.devices.get(device_id or "")
        if new is None or rec is None or new.state in ("unknown", "unavailable", ""):
            return
        old = event.data.get("old_state")
        if new.entity_id.startswith("event."):
            if old is None or old.state == new.state:  # first state after startup, or an attribute-only update
                return
            value = new.attributes.get("event_type")
        else:
            value = new.state
        action = normalize_action_state(rec.model, value)
        if action is None:
            if value:
                self._dispatch(rec, UNRECOGNIZED, {"raw": str(value)})
            return
        self._dispatch(rec, action, {})

    @callback
    def _dispatch(self, rec: Recognized, action: str, extra: dict[str, Any]) -> None:
        now = monotonic()
        key = (rec.device_id, action)
        if action != UNRECOGNIZED and now - self._last_press.get(key, -1.0) < DUPLICATE_WINDOW_S:
            return  # some remotes send each press to two bound destinations a millisecond apart
        self._last_press[key] = now
        self.hass.bus.async_fire(
            EVENT_BUTTON,
            {"device_id": rec.device_id, "name": rec.name, "model": rec.model.key, "action": action, **extra},
        )
        async_dispatcher_send(self.hass, SIGNAL_BUTTON.format(device_id=rec.device_id), action, extra)
        if is_stop(action):
            self._stop_repeats(rec.device_id)
        for link in self.links:
            if link.device_id == rec.device_id and link.button == action:
                self._start_link(link)

    # ───────────────────────── running links ─────────────────────────

    @callback
    def _start_link(self, link: Link) -> None:
        existing = self._repeaters.get(link.id)
        if existing is not None:  # another hold event: keep going
            existing[2][0] = monotonic() + REPEAT_MAX_S
            return
        if link.repeat and can_repeat(link.action):
            deadline = [monotonic() + REPEAT_MAX_S]
            task = self.hass.async_create_background_task(self._repeat(link, deadline), f"{DOMAIN} repeat {link.id}")
            self._repeaters[link.id] = (link.device_id, task, deadline)
        else:
            self.hass.async_create_task(self._execute(link), f"{DOMAIN} link {link.id}")

    async def _repeat(self, link: Link, deadline: list[float]) -> None:
        try:
            while monotonic() < deadline[0]:
                await self._execute(link)
                await asyncio.sleep(REPEAT_INTERVAL_S)
        finally:
            self._repeaters.pop(link.id, None)

    @callback
    def _stop_repeats(self, device_id: str) -> None:
        for link_id, (dev, task, _) in list(self._repeaters.items()):
            if dev == device_id:
                task.cancel()
                self._repeaters.pop(link_id, None)

    async def _execute(self, link: Link) -> None:
        state = self.hass.states.get(link.entity_id)
        if state is None:
            _LOGGER.warning("Link target %s does not exist; was it renamed or removed?", link.entity_id)
            return
        call = build_call(link, state)
        if call is None:
            _LOGGER.debug("Nothing to do for %s on %s (%s)", link.action, link.entity_id, state.state)
            return
        try:
            await self.hass.services.async_call(call.domain, call.service, call.data, blocking=False, context=Context())
        except HomeAssistantError as err:
            _LOGGER.warning("Link %s → %s failed: %s", link.button, link.entity_id, err)


def _jsonable(data: Mapping[str, Any]) -> dict[str, Any]:
    """The parts of a raw event worth showing: enough to diagnose an unrecognised button."""
    return {k: data[k] for k in ("cluster_id", "endpoint_id", "command", "args", "params") if k in data}
