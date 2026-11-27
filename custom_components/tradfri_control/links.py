"""Links: a button on an IKEA remote → an action on any Home Assistant entity (light, outlet, cover, speaker…)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.core import State

# action → (domains it applies to, whether holding the button may repeat it)
ACTIONS: dict[str, tuple[frozenset[str], bool]] = {
    "toggle": (frozenset({"light", "switch", "fan", "input_boolean", "cover", "media_player", "humidifier", "siren"}), False),
    "turn_on": (frozenset({"light", "switch", "fan", "input_boolean", "media_player", "humidifier", "siren"}), False),
    "turn_off": (frozenset({"light", "switch", "fan", "input_boolean", "media_player", "humidifier", "siren"}), False),
    "brightness_up": (frozenset({"light"}), True),
    "brightness_down": (frozenset({"light"}), True),
    "color_temp_warmer": (frozenset({"light"}), True),
    "color_temp_cooler": (frozenset({"light"}), True),
    "fan_faster": (frozenset({"fan"}), True),
    "fan_slower": (frozenset({"fan"}), True),
    "open": (frozenset({"cover"}), False),
    "close": (frozenset({"cover"}), False),
    "stop": (frozenset({"cover"}), False),
    "play_pause": (frozenset({"media_player"}), False),
    "next_track": (frozenset({"media_player"}), False),
    "previous_track": (frozenset({"media_player"}), False),
    "volume_up": (frozenset({"media_player"}), True),
    "volume_down": (frozenset({"media_player"}), True),
    "mute": (frozenset({"media_player"}), False),
    "activate": (frozenset({"scene", "script", "button", "input_button", "automation"}), False),
}

TARGET_DOMAINS: tuple[str, ...] = tuple(sorted({d for domains, _ in ACTIONS.values() for d in domains}))

DEFAULT_STEP = 15


def actions_for_domain(domain: str) -> list[str]:
    """Actions that make sense for an entity domain, in a sensible display order."""
    return [a for a, (domains, _) in ACTIONS.items() if domain in domains]


def can_repeat(action: str) -> bool:
    return ACTIONS.get(action, (frozenset(), False))[1]


@dataclass(frozen=True)
class Link:
    """One configured link. Stored in the config entry's options as a plain dict."""

    id: str
    device_id: str  # Home Assistant device registry id of the remote
    button: str  # a name from models.py
    entity_id: str
    action: str
    step: int = DEFAULT_STEP  # percent, for dimming / colour temperature / fan / volume steps
    repeat: bool = False  # keep repeating while the button is held

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "device_id": self.device_id, "button": self.button, "entity_id": self.entity_id,
            "action": self.action, "step": self.step, "repeat": self.repeat,
        }

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> "Link | None":
        """Parse a stored link; returns None for anything malformed so one bad entry can't break the rest."""
        try:
            link = Link(
                id=str(raw["id"]), device_id=str(raw["device_id"]), button=str(raw["button"]),
                entity_id=str(raw["entity_id"]), action=str(raw["action"]),
                step=int(raw.get("step", DEFAULT_STEP)), repeat=bool(raw.get("repeat", False)),
            )
        except (KeyError, TypeError, ValueError):
            return None
        if link.action not in ACTIONS or "." not in link.entity_id:
            return None
        return link

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    def valid(self) -> bool:
        """The action must make sense for the entity's domain."""
        return self.domain in ACTIONS[self.action][0] and 1 <= self.step <= 100


@dataclass(frozen=True)
class ServiceCall:
    domain: str
    service: str
    data: dict[str, Any]


def build_call(link: Link, state: State | None) -> ServiceCall | None:
    """The Home Assistant service call for a link, given the target's current state. None if nothing sensible to do."""
    entity = {"entity_id": link.entity_id}
    domain, action, step = link.domain, link.action, link.step

    if action in ("toggle", "turn_on", "turn_off"):
        service = {"toggle": "toggle", "turn_on": "turn_on", "turn_off": "turn_off"}[action]
        if domain == "cover":
            return ServiceCall("cover", "toggle", entity) if action == "toggle" else None
        return ServiceCall(domain, service, entity)

    if domain == "light":
        if action == "brightness_up":
            return ServiceCall("light", "turn_on", {**entity, "brightness_step_pct": step})
        if action == "brightness_down":
            return ServiceCall("light", "turn_on", {**entity, "brightness_step_pct": -step})
        if action in ("color_temp_warmer", "color_temp_cooler"):
            return _color_temp_call(link, state, entity)

    if domain == "fan" and action in ("fan_faster", "fan_slower"):
        service = "increase_speed" if action == "fan_faster" else "decrease_speed"
        return ServiceCall("fan", service, {**entity, "percentage_step": step})

    if domain == "cover":
        service = {"open": "open_cover", "close": "close_cover", "stop": "stop_cover"}.get(action)
        return ServiceCall("cover", service, entity) if service else None

    if domain == "media_player":
        simple = {
            "play_pause": "media_play_pause", "next_track": "media_next_track", "previous_track": "media_previous_track",
            "volume_up": "volume_up", "volume_down": "volume_down",
        }
        if action in simple:
            return ServiceCall("media_player", simple[action], entity)
        if action == "mute":
            muted = bool(state.attributes.get("is_volume_muted")) if state else False
            return ServiceCall("media_player", "volume_mute", {**entity, "is_volume_muted": not muted})

    if action == "activate":
        service = {"scene": "turn_on", "script": "turn_on", "button": "press", "input_button": "press", "automation": "trigger"}.get(domain)
        return ServiceCall(domain, service, entity) if service else None

    return None


def _color_temp_call(link: Link, state: State | None, entity: dict[str, Any]) -> ServiceCall | None:
    """Move the colour temperature by a percentage of the light's own range. Needs the light to report it."""
    if state is None:
        return None
    attrs = state.attributes
    current, low, high = attrs.get("color_temp_kelvin"), attrs.get("min_color_temp_kelvin"), attrs.get("max_color_temp_kelvin")
    if not all(isinstance(v, (int, float)) for v in (current, low, high)) or high <= low:
        return None  # the light is off, or has no adjustable colour temperature
    delta = (high - low) * link.step / 100
    target = current - delta if link.action == "color_temp_warmer" else current + delta
    return ServiceCall("light", "turn_on", {**entity, "color_temp_kelvin": int(round(min(high, max(low, target))))})
