"""Catalogue of IKEA remotes and buttons, and how to recognise them in Home Assistant's device registry.

Button names follow zigbee-herdsman-converters (what Zigbee2MQTT publishes), so they are exact for Z2M. ZHA
delivers raw Zigbee commands instead; ``normalize.py`` translates those into these same names.
"""

from __future__ import annotations

from dataclasses import dataclass
import re


def _norm(value: str | None) -> str:
    """Lower-case and strip everything but letters and digits, so 'SYMFONISK sound remote, gen 2' == 'symfonisk sound remote gen2'."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


@dataclass(frozen=True)
class IkeaModel:
    """One supported IKEA remote or button."""

    key: str
    name: str
    kind: str  # "remote" | "button"
    buttons: tuple[str, ...]
    # Strings that identify it. ZHA reports the Zigbee model id; Z2M reports a description and the E-code.
    aliases: tuple[str, ...]


_DOTS = tuple(f"dots_{n}_{a}" for n in (1, 2) for a in ("initial_press", "long_press", "short_release", "long_release", "double_press"))
_SOMRIG = tuple(f"{n}_{a}" for n in (1, 2) for a in ("initial_press", "long_press", "short_release", "long_release", "double_press"))
_ARROWS = tuple(f"arrow_{d}_{a}" for d in ("left", "right") for a in ("click", "hold", "release"))

MODELS: tuple[IkeaModel, ...] = (
    IkeaModel(
        "E2123", "SYMFONISK sound remote, gen 2", "remote",
        ("toggle", "track_previous", "track_next", "volume_up", "volume_down", "volume_up_hold", "volume_down_hold", *_DOTS),
        ("SYMFONISK sound remote gen2", "E2123"),
    ),
    IkeaModel(
        "E1524", "TRADFRI remote control", "remote",
        ("toggle", "brightness_up_click", "brightness_down_click", "brightness_up_hold", "brightness_up_release",
         "brightness_down_hold", "brightness_down_release", "toggle_hold", *_ARROWS),
        ("TRADFRI remote control", "E1524", "E1810"),
    ),
    IkeaModel(
        "E2001", "STYRBAR remote control", "remote",
        ("on", "off", "brightness_move_up", "brightness_move_down", "brightness_stop", *_ARROWS),
        ("Remote Control N2", "STYRBAR", "E2001", "E2002", "E2313"),
    ),
    IkeaModel(
        "E1743", "TRADFRI on/off switch", "button",
        ("on", "off", "brightness_move_up", "brightness_move_down", "brightness_stop"),
        ("TRADFRI on/off switch", "E1743"),
    ),
    IkeaModel(
        "E2201", "RODRET wireless dimmer/power switch", "button",
        ("on", "off", "brightness_move_up", "brightness_move_down", "brightness_stop"),
        ("RODRET Dimmer", "RODRET wireless dimmer", "E2201"),
    ),
    IkeaModel(
        "E1812", "TRADFRI shortcut button", "button",
        ("on", "off", "brightness_move_up", "brightness_stop"),
        ("TRADFRI SHORTCUT Button", "E1812"),
    ),
    IkeaModel(
        "E2213", "SOMRIG shortcut button", "button",
        _SOMRIG,
        ("SOMRIG shortcut button", "E2213"),
    ),
    IkeaModel(
        "E1744", "SYMFONISK sound remote, gen 1", "remote",
        ("toggle", "brightness_move_up", "brightness_move_down", "brightness_stop", "brightness_step_up", "brightness_step_down"),
        ("SYMFONISK Sound Controller", "E1744"),
    ),
    IkeaModel(
        "E1766", "TRADFRI open/close remote", "remote",
        ("open", "close", "stop"),
        ("TRADFRI open/close remote", "E1766"),
    ),
)

BY_KEY: dict[str, IkeaModel] = {m.key: m for m in MODELS}


def is_ikea(manufacturer: str | None) -> bool:
    """Whether a registry manufacturer string is IKEA ('IKEA of Sweden', 'IKEA', …)."""
    return "ikea" in (manufacturer or "").lower()


def match_model(manufacturer: str | None, *model_strings: str | None) -> IkeaModel | None:
    """Find the catalogue entry for a device, from any of the strings the registry holds about it."""
    if not is_ikea(manufacturer):
        return None
    haystacks = [_norm(s) for s in model_strings if s]
    best: tuple[int, IkeaModel] | None = None
    for model in MODELS:
        for alias in model.aliases:
            n = _norm(alias)
            if not n:
                continue
            for h in haystacks:
                # Exact equality beats "contains", and longer aliases beat shorter ones (avoids E1524 vs a longer name).
                score = (1000 if h == n else 0) + len(n) if n in h else 0
                if score and (best is None or score > best[0]):
                    best = (score, model)
    return best[1] if best else None
