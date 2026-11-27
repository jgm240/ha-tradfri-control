"""Which actions make sense for which entities, and the service calls they become."""

from __future__ import annotations

import pytest

from homeassistant.core import State

from custom_components.tradfri_control.links import ACTIONS, Link, actions_for_domain, build_call, can_repeat


def link(entity: str, action: str, step: int = 15, **kw) -> Link:
    return Link(id="x", device_id="d", button="toggle", entity_id=entity, action=action, step=step, **kw)


@pytest.mark.parametrize(
    ("entity", "action", "service"),
    [
        ("light.a", "toggle", ("light", "toggle")), ("switch.a", "toggle", ("switch", "toggle")),
        ("switch.a", "turn_on", ("switch", "turn_on")), ("fan.a", "turn_off", ("fan", "turn_off")),
        ("input_boolean.a", "toggle", ("input_boolean", "toggle")), ("cover.a", "toggle", ("cover", "toggle")),
        ("cover.a", "open", ("cover", "open_cover")), ("cover.a", "close", ("cover", "close_cover")), ("cover.a", "stop", ("cover", "stop_cover")),
        ("media_player.a", "play_pause", ("media_player", "media_play_pause")), ("media_player.a", "next_track", ("media_player", "media_next_track")),
        ("media_player.a", "previous_track", ("media_player", "media_previous_track")), ("media_player.a", "volume_up", ("media_player", "volume_up")),
        ("scene.a", "activate", ("scene", "turn_on")), ("script.a", "activate", ("script", "turn_on")),
        ("button.a", "activate", ("button", "press")), ("automation.a", "activate", ("automation", "trigger")),
    ],
)
def test_simple_actions(entity: str, action: str, service: tuple[str, str]) -> None:
    call = build_call(link(entity, action), State(entity, "on"))
    assert call is not None and (call.domain, call.service) == service
    assert call.data == {"entity_id": entity}


def test_cover_cannot_be_turned_on_or_off_like_a_switch() -> None:
    assert build_call(link("cover.a", "turn_on"), State("cover.a", "closed")) is None


def test_brightness_steps_go_in_the_right_direction() -> None:
    up = build_call(link("light.a", "brightness_up", 20), State("light.a", "on"))
    dn = build_call(link("light.a", "brightness_down", 20), State("light.a", "on"))
    assert up.data["brightness_step_pct"] == 20 and dn.data["brightness_step_pct"] == -20


def test_colour_temperature_moves_within_the_lights_own_range() -> None:
    attrs = {"color_temp_kelvin": 3000, "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 4000}
    warmer = build_call(link("light.a", "color_temp_warmer", 25), State("light.a", "on", attrs))
    cooler = build_call(link("light.a", "color_temp_cooler", 25), State("light.a", "on", attrs))
    assert warmer.data["color_temp_kelvin"] == 2500 and cooler.data["color_temp_kelvin"] == 3500
    edge = {**attrs, "color_temp_kelvin": 3900}
    assert build_call(link("light.a", "color_temp_cooler", 50), State("light.a", "on", edge)).data["color_temp_kelvin"] == 4000, "clamped to the max"


def test_colour_temperature_does_nothing_if_the_light_cannot_report_it() -> None:
    assert build_call(link("light.a", "color_temp_warmer"), State("light.a", "off", {})) is None
    assert build_call(link("light.a", "color_temp_warmer"), None) is None
    assert build_call(link("light.a", "color_temp_warmer"), State("light.a", "on", {"color_temp_kelvin": 3000, "min_color_temp_kelvin": 4000, "max_color_temp_kelvin": 4000})) is None


def test_fan_speed_and_mute() -> None:
    fast = build_call(link("fan.a", "fan_faster", 10), State("fan.a", "on"))
    assert (fast.service, fast.data["percentage_step"]) == ("increase_speed", 10)
    muted = build_call(link("media_player.a", "mute"), State("media_player.a", "on", {"is_volume_muted": True}))
    assert muted.data["is_volume_muted"] is False
    unmuted = build_call(link("media_player.a", "mute"), State("media_player.a", "on", {"is_volume_muted": False}))
    assert unmuted.data["is_volume_muted"] is True


def test_every_action_has_at_least_one_domain_and_builds_for_it() -> None:
    for action, (domains, _) in ACTIONS.items():
        assert domains, action
        for domain in domains:
            attrs = {"color_temp_kelvin": 3000, "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 4000}
            call = build_call(link(f"{domain}.x", action), State(f"{domain}.x", "on", attrs))
            valid = link(f"{domain}.x", action).valid()
            assert valid, f"{action} should be valid for {domain}"
            # Some combinations are valid choices but need a capability at run time; none may raise.
            assert call is None or call.domain


def test_actions_are_rejected_for_the_wrong_kind_of_entity() -> None:
    assert not link("switch.a", "brightness_up").valid()
    assert not link("light.a", "open").valid()
    assert not link("light.a", "volume_up").valid()
    assert not link("light.a", "toggle", step=0).valid()
    assert not link("light.a", "toggle", step=101).valid()
    assert "brightness_up" in actions_for_domain("light") and "brightness_up" not in actions_for_domain("switch")


def test_only_dimming_like_actions_can_repeat() -> None:
    assert can_repeat("brightness_up") and can_repeat("volume_down") and can_repeat("fan_faster")
    assert not can_repeat("toggle") and not can_repeat("activate") and not can_repeat("open")


def test_stored_links_round_trip_and_bad_ones_are_rejected() -> None:
    original = link("light.a", "brightness_up", 7, repeat=True)
    assert Link.from_dict(original.as_dict()) == original
    for bad in ({}, {"id": 1}, {**original.as_dict(), "action": "explode"}, {**original.as_dict(), "entity_id": "nodomain"}, {**original.as_dict(), "step": "many"}):
        assert Link.from_dict(bad) is None
