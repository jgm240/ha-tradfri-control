"""Recognising devices from the strings each Zigbee integration puts in the device registry."""

from __future__ import annotations

import pytest

from custom_components.tradfri_control.models import MODELS, is_ikea, match_model


@pytest.mark.parametrize(
    ("manufacturer", "model", "model_id", "expected"),
    [
        # ZHA: manufacturer "IKEA of Sweden", model = the Zigbee model id
        ("IKEA of Sweden", "SYMFONISK sound remote gen2", None, "E2123"),
        ("IKEA of Sweden", "TRADFRI remote control", None, "E1524"),
        ("IKEA of Sweden", "TRADFRI on/off switch", None, "E1743"),
        ("IKEA of Sweden", "TRADFRI SHORTCUT Button", None, "E1812"),
        ("IKEA of Sweden", "RODRET Dimmer", None, "E2201"),
        ("IKEA of Sweden", "SOMRIG shortcut button", None, "E2213"),
        ("IKEA of Sweden", "TRADFRI open/close remote", None, "E1766"),
        ("IKEA of Sweden", "SYMFONISK Sound Controller", None, "E1744"),
        ("IKEA of Sweden", "Remote Control N2", None, "E2001"),
        # Zigbee2MQTT: manufacturer "IKEA", model = description, model_id = E-code
        ("IKEA", "SYMFONISK sound remote, gen 2", "E2123", "E2123"),
        ("IKEA", "TRADFRI remote control", "E1524/E1810", "E1524"),
        ("IKEA", "STYRBAR remote control", "E2001/E2002/E2313", "E2001"),
        ("IKEA", "TRADFRI on/off switch", "E1743", "E1743"),
        # case and punctuation don't matter
        ("ikea of sweden", "symfonisk SOUND remote GEN 2", None, "E2123"),
    ],
)
def test_recognises_devices_as_each_integration_names_them(manufacturer, model, model_id, expected) -> None:
    found = match_model(manufacturer, model, model_id)
    assert found is not None and found.key == expected


@pytest.mark.parametrize(
    ("manufacturer", "model"),
    [
        ("Philips", "SYMFONISK sound remote gen2"),  # right model name, wrong maker
        ("IKEA of Sweden", "TRADFRI bulb E27 WS opal 980lm"),  # an IKEA device that isn't a remote we support
        ("IKEA of Sweden", "TRADFRI control outlet"),
        ("IKEA of Sweden", ""),
        (None, None),
        ("IKEA of Sweden", None),
    ],
)
def test_does_not_claim_devices_it_does_not_support(manufacturer, model) -> None:
    assert match_model(manufacturer, model, None) is None


def test_catalogue_is_consistent() -> None:
    keys = [m.key for m in MODELS]
    assert len(keys) == len(set(keys))
    for m in MODELS:
        assert m.buttons and len(m.buttons) == len(set(m.buttons)), m.key
        assert all(b == b.lower() and " " not in b for b in m.buttons), m.key
    assert is_ikea("IKEA of Sweden") and is_ikea("IKEA") and not is_ikea("Philips") and not is_ikea(None)
