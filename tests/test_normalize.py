"""The ZHA translation is checked against the real zha-quirks IKEA trigger tables, not against my own assumptions."""

from __future__ import annotations

import importlib
import inspect
import os
import pkgutil

import pytest

from custom_components.tradfri_control.models import MODELS, match_model
from custom_components.tradfri_control.normalize import is_stop, normalize_zha

if os.environ.get("CI"):
    import zhaquirks.ikea as zhaquirks_ikea  # in CI a missing zha-quirks is a failure, not a skip
else:
    zhaquirks_ikea = pytest.importorskip("zhaquirks.ikea")


def _quirk_triggers():
    """Yield (model catalogue entry, quirk class name, (type, subtype), event data) for every IKEA trigger we support."""
    seen = set()
    for info in pkgutil.iter_modules(zhaquirks_ikea.__path__):
        module = importlib.import_module(f"zhaquirks.ikea.{info.name}")
        for name, cls in inspect.getmembers(module, inspect.isclass):
            triggers = getattr(cls, "device_automation_triggers", None)
            signature = getattr(cls, "signature", None)
            if not isinstance(triggers, dict) or not isinstance(signature, dict) or cls.__module__ != module.__name__:
                continue
            for _, model_string in signature.get("models_info", []):
                model = match_model("IKEA of Sweden", model_string)
                if model is None:
                    continue
                for trigger_key, data in triggers.items():
                    key = (model.key, name, trigger_key)
                    if key in seen:
                        continue
                    seen.add(key)
                    yield model, name, trigger_key, dict(data)


QUIRK_CASES = list(_quirk_triggers())


def test_the_real_quirks_cover_every_supported_remote() -> None:
    """If this fails the quirk discovery broke, and the parametrised test below would silently check nothing."""
    covered = {m.key for m, *_ in QUIRK_CASES}
    assert {"E2123", "E1524", "E1743", "E2201", "E1812", "E2213", "E1744", "E1766"} <= covered
    assert len(QUIRK_CASES) > 60


@pytest.mark.parametrize(("model", "cls", "trigger", "data"), QUIRK_CASES, ids=lambda v: str(v)[:60])
def test_every_real_zha_trigger_maps_to_a_known_button(model, cls, trigger, data) -> None:
    event = {"device_ieee": "00:11:22:33:44:55:66:77", "unique_id": "x", **data}
    action = normalize_zha(model, event)
    assert action is not None, f"{cls} {trigger} {data} was not recognised"
    assert action in model.buttons, f"{action!r} is not a listed button of {model.key}"


def test_symfonisk_gen2_exact_mapping() -> None:
    """The remote this project was built around, with the ZHA payloads from its quirk."""
    model = next(m for m in MODELS if m.key == "E2123")
    ev = lambda **kw: {"cluster_id": 8, "endpoint_id": 1, **kw}  # noqa: E731
    assert normalize_zha(model, {"cluster_id": 6, "endpoint_id": 1, "command": "toggle"}) == "toggle"
    assert normalize_zha(model, ev(command="move_with_on_off", params={"move_mode": 0, "rate": 83})) == "volume_up"
    assert normalize_zha(model, ev(command="move_with_on_off", params={"move_mode": 1, "rate": 83})) == "volume_down"
    assert normalize_zha(model, ev(command="move", params={"move_mode": 0})) == "volume_up_hold"
    assert normalize_zha(model, ev(command="move", params={"move_mode": 1})) == "volume_down_hold"
    assert normalize_zha(model, ev(command="step", params={"step_mode": 0, "step_size": 1})) == "track_next"
    assert normalize_zha(model, ev(command="step", params={"step_mode": 1, "step_size": 1})) == "track_previous"
    # The two "dots" buttons are separate endpoints (2 and 3) on current firmware.
    assert normalize_zha(model, {"endpoint_id": 2, "command": "initial_press"}) == "dots_1_initial_press"
    assert normalize_zha(model, {"endpoint_id": 3, "command": "long_release"}) == "dots_2_long_release"
    assert normalize_zha(model, {"endpoint_id": 3, "command": "multi_press_complete"}) == "dots_2_double_press"
    # ...and on older firmware one command carries the button and event in its params.
    assert normalize_zha(model, {"command": "shortcut_v1_events", "params": {"shortcut_button": 2, "shortcut_event": 3}}) == "dots_2_long_press"


def test_unknown_events_are_not_guessed() -> None:
    model = next(m for m in MODELS if m.key == "E2123")
    assert normalize_zha(model, {"cluster_id": 8, "command": "move", "params": {"move_mode": 7}}) is None
    assert normalize_zha(model, {"command": "something_new"}) is None
    assert normalize_zha(model, {}) is None
    # a "params" that isn't a mapping must not crash
    assert normalize_zha(model, {"cluster_id": 8, "command": "move", "params": [0]}) is None


@pytest.mark.parametrize(
    ("action", "stops"),
    [("brightness_up_release", True), ("brightness_stop", True), ("stop", True), ("arrow_left_release", True),
     ("volume_up", False), ("volume_up_hold", False), ("toggle", False), ("dots_1_short_release", True),
     ("brightness_up_hold", False)],
)
def test_stop_detection(action: str, stops: bool) -> None:
    assert is_stop(action) is stops
