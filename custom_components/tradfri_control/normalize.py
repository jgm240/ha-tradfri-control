"""Turn the events Home Assistant sees from IKEA remotes into one vocabulary of button names.

Two sources:

* Zigbee2MQTT already publishes the names in ``models.py`` (they come from zigbee-herdsman-converters), so they
  pass straight through.
* ZHA fires ``zha_event`` with a raw Zigbee command (cluster, command name, params, endpoint). The rules below
  translate those. They were written from, and are tested against, the real ``zha-quirks`` IKEA trigger tables.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .models import IkeaModel


@dataclass(frozen=True)
class Rule:
    """If every field here matches the event, the press is ``action``. ``params`` match as a subset."""

    action: str
    command: str | None = None
    cluster_id: int | None = None
    endpoint_id: int | None = None
    params: tuple[tuple[str, Any], ...] = ()

    def matches(self, data: Mapping[str, Any]) -> bool:
        if self.command is not None and data.get("command") != self.command:
            return False
        if self.cluster_id is not None and data.get("cluster_id") != self.cluster_id:
            return False
        if self.endpoint_id is not None and data.get("endpoint_id") != self.endpoint_id:
            return False
        if self.params:
            params = data.get("params")
            if not isinstance(params, Mapping):
                return False
            return all(params.get(k) == v for k, v in self.params)
        return True


def _r(action: str, command: str | None = None, cluster: int | None = None, ep: int | None = None, **params: Any) -> Rule:
    return Rule(action, command, cluster, ep, tuple(params.items()))


ON_OFF, SCENES, LEVEL = 6, 5, 8

# Dimmer buttons shared by the on/off switch, RODRET and the shortcut button.
_TWO_BUTTON = (
    _r("on", "on", ON_OFF),
    _r("off", "off", ON_OFF),
    _r("brightness_move_up", "move_with_on_off", LEVEL, move_mode=0),
    _r("brightness_move_down", "move", LEVEL, move_mode=1),
    _r("brightness_stop", "move_up_release", LEVEL),
    _r("brightness_stop", "move_down_release", LEVEL),
    _r("brightness_stop", "stop_with_on_off", LEVEL),
    _r("brightness_stop", "stop", LEVEL),
)

# The TRADFRI/STYRBAR arrow buttons arrive on the scenes cluster with a code that says which side.
_ARROWS = (
    _r("arrow_left_click", "press", SCENES, param1=257),
    _r("arrow_right_click", "press", SCENES, param1=256),
    _r("arrow_left_hold", "hold", SCENES, param1=3329),
    _r("arrow_right_hold", "hold", SCENES, param1=3328),
)

_DOTS_V2 = {
    "initial_press": "initial_press",
    "short_release": "short_release",
    "long_press": "long_press",
    "long_release": "long_release",
    "multi_press_complete": "double_press",
}
# Firmware 1.0.012 sends one command with the button and event in params (1 = press, 2 = double, 3 = long).
_DOTS_V1_EVENTS = {1: "initial_press", 2: "double_press", 3: "long_press"}


def _dots_rules(first_endpoint: int, prefix: str) -> tuple[Rule, ...]:
    """Rules for remotes whose extra buttons are their own endpoints (SYMFONISK gen 2: endpoints 2 and 3)."""
    rules: list[Rule] = []
    for n in (1, 2):
        for command, suffix in _DOTS_V2.items():
            rules.append(_r(f"{prefix}{n}_{suffix}", command, None, first_endpoint + n - 1))
    return tuple(rules)


def _dots_v1_rules() -> tuple[Rule, ...]:
    return tuple(
        _r(f"dots_{n}_{suffix}", "shortcut_v1_events", None, None, shortcut_button=n, shortcut_event=e)
        for n in (1, 2)
        for e, suffix in _DOTS_V1_EVENTS.items()
    )


RULES: dict[str, tuple[Rule, ...]] = {
    "E2123": (
        _r("toggle", "toggle", ON_OFF),
        _r("volume_up", "move_with_on_off", LEVEL, move_mode=0),
        _r("volume_down", "move_with_on_off", LEVEL, move_mode=1),
        _r("volume_up_hold", "move", LEVEL, move_mode=0),
        _r("volume_down_hold", "move", LEVEL, move_mode=1),
        _r("track_next", "step", LEVEL, step_mode=0),
        _r("track_previous", "step", LEVEL, step_mode=1),
        *_dots_rules(2, "dots_"),
        *_dots_v1_rules(),
    ),
    "E1524": (
        _r("toggle", "toggle", ON_OFF),
        _r("toggle_hold", "release", SCENES, param1=0),
        _r("brightness_up_click", "step_with_on_off", LEVEL, step_mode=0),
        _r("brightness_down_click", "step", LEVEL, step_mode=1),
        _r("brightness_up_hold", "move_with_on_off", LEVEL, move_mode=0),
        _r("brightness_down_hold", "move", LEVEL, move_mode=1),
        _r("brightness_up_release", "move_up_release", LEVEL),
        _r("brightness_down_release", "move_down_release", LEVEL),
        *_ARROWS,
    ),
    "E2001": (*_TWO_BUTTON, *_ARROWS),
    "E1743": _TWO_BUTTON,
    "E2201": _TWO_BUTTON,
    "E1812": _TWO_BUTTON,
    "E2213": tuple(
        _r(f"{ep}_{suffix}", command, None, ep)
        for ep in (1, 2)
        for command, suffix in _DOTS_V2.items()
    ),
    "E1744": (
        _r("toggle", "toggle", ON_OFF),
        _r("brightness_move_up", "move", LEVEL, move_mode=0),
        _r("brightness_move_down", "move", LEVEL, move_mode=1),
        _r("brightness_stop", "stop", LEVEL),
        _r("brightness_step_up", "step", LEVEL, step_mode=0),
        _r("brightness_step_down", "step", LEVEL, step_mode=1),
    ),
    "E1766": (
        _r("open", "up_open"),
        _r("close", "down_close"),
        _r("stop", "stop_opening"),
        _r("stop", "stop_closing"),
    ),
}


def normalize_zha(model: IkeaModel, data: Mapping[str, Any]) -> str | None:
    """Translate one ``zha_event`` payload into a button name from ``model.buttons``, or None if not recognised."""
    for rule in RULES.get(model.key, ()):
        if rule.matches(data):
            return rule.action
    return None


def normalize_action_state(model: IkeaModel, value: str | None) -> str | None:
    """Zigbee2MQTT button names are already canonical. Returns it when it's a known button, else None."""
    if value and value in model.buttons:
        return value
    return None


def is_stop(action: str) -> bool:
    """Whether a button name ends a hold (release / stop)."""
    return action.endswith("_release") or action.endswith("_stop") or action == "stop" or action.startswith("stop_")
