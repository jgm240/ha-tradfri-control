# TRADFRI Control for Home Assistant

[![Tests](https://github.com/jgm240/ha-tradfri-control/actions/workflows/tests.yml/badge.svg)](https://github.com/jgm240/ha-tradfri-control/actions/workflows/tests.yml)
[![Validate](https://github.com/jgm240/ha-tradfri-control/actions/workflows/validate.yml/badge.svg)](https://github.com/jgm240/ha-tradfri-control/actions/workflows/validate.yml)

Recognises your IKEA TRADFRI / SYMFONISK / STYRBAR / RODRET / SOMRIG remotes and buttons in Home Assistant, shows every
button press as a proper event on the device, and lets you **link any button to any entity**: switch an outlet, dim a
light, change its colour temperature, open a cover, skip a track, run a scene.

It adds no Zigbee radio of its own. It builds on the Zigbee integration you already use (**ZHA** or **Zigbee2MQTT**),
so there is nothing extra to pair and nothing else to run.

## Install (HACS)

1. In HACS, open the **⋮ menu → Custom repositories**.
2. Add `https://github.com/jgm240/ha-tradfri-control` with category **Integration**.
3. Find **TRADFRI Control** in HACS, **Download**, then **restart Home Assistant**.
4. **Settings → Devices & services → Add integration → TRADFRI Control**. There is nothing to fill in.

Your IKEA remotes must already be added through ZHA, or through Zigbee2MQTT (with Home Assistant's MQTT integration).

## Link a button to an entity

**Settings → Devices & services → TRADFRI Control → Configure → Link a button to an entity**

1. Pick the remote. Only IKEA remotes and buttons found in your devices are listed.
2. Pick the **button** (the list is specific to that remote model), the **entity** to control, and the **action**.
3. For dimming, colour temperature, fan speed and volume you can set the **step size** and **repeat while held**.

Links take effect immediately. Use **Remove links** in the same menu to delete them.

| Entity type | Actions |
|---|---|
| light | toggle, on, off, brighter, dimmer, warmer, cooler |
| switch / outlet, input_boolean | toggle, on, off |
| fan | toggle, on, off, faster, slower |
| cover | open, close, stop, toggle |
| media_player | play/pause, next, previous, volume up/down, mute, on, off, toggle |
| scene, script, button, automation | activate |

Brightness and colour temperature are relative to the light's own range, so it works for any light, not just IKEA's.

### Using the presses in your own automations

Each recognised remote gets a **Button** event entity on its existing device. Its event types are the remote's buttons
(`toggle`, `volume_up`, `track_next`, `dots_1_initial_press`, …), so you can trigger on it from the automation editor.
Every press is also fired on the event bus as `tradfri_control_button` with `device_id`, `model` and `action`.

## Supported remotes

| Remote | Model | ZHA | Zigbee2MQTT |
|---|---|---|---|
| SYMFONISK sound remote, gen 2 | E2123 | ✅ incl. both "dots" buttons, both firmware variants | ✅ |
| TRADFRI remote control | E1524 / E1810 | ✅ | ✅ |
| TRADFRI on/off switch | E1743 | ✅ | ✅ |
| RODRET dimmer | E2201 | ✅ | ✅ |
| TRADFRI shortcut button | E1812 | ✅ | ✅ |
| SOMRIG shortcut button | E2213 | ✅ | ✅ |
| SYMFONISK sound controller, gen 1 | E1744 | ✅ | ✅ |
| TRADFRI open/close remote | E1766 | ✅ | ✅ |
| STYRBAR remote control | E2001 / E2002 | ⚠️ best effort | ✅ |

"✅" for ZHA means the translation was checked against every trigger the real `zha-quirks` package defines for that model
(see *How it's tested*). Anything it can't translate is **never guessed**: it is reported as the `unrecognized` event
with the raw Zigbee command attached, and logged once, so it can be reported and added.

### Holding a button

Dimming buttons repeat while held if you turn on **repeat while held**, and stop on release. The SYMFONISK gen 2 sends
no release event, so its repeat stops on the next press of any of its buttons, or after 8 seconds.

Some remotes send each press to two bound destinations a millisecond apart, so you would see every press twice.
The integration drops the second copy. A deliberate second press is still counted.

## How it's tested, and what is not

- **235 tests run in Home Assistant's official test harness** (`pytest-homeassistant-custom-component`): setup, device
  recognition, the event entity, link execution, hold-to-repeat, the full options flow, and unloading.
- **The ZHA translation is checked against the real IKEA quirks.** The test enumerates every trigger that `zha-quirks`
  defines for these remotes and requires each to map to a valid button of its model.
- The tests were also run against deliberately broken code to confirm they fail when they should.
- **Not tested: a live Home Assistant with real remotes.** The Zigbee2MQTT path is tested with synthetic registry
  entries and entity states, not a real Zigbee2MQTT install.
- Developed against Home Assistant 2026.2. `hacs.json` declares 2025.1 as the minimum, but older versions are untested.

## Troubleshooting

- **A remote isn't listed when adding a link.** It must already exist as a device in ZHA or Zigbee2MQTT, with IKEA as the
  manufacturer.
- **A button reports `unrecognized`.** Enable debug logging and open an issue with the logged event:
  ```yaml
  logger:
    logs:
      custom_components.tradfri_control: debug
  ```
- **Presses arrive twice in your own automation.** Use the `Button` event entity or the `tradfri_control_button` bus event,
  which are de-duplicated. Raw `zha_event` triggers are not.

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

## License

MIT
