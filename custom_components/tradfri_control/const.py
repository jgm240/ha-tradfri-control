"""Constants for TRADFRI Control."""

DOMAIN = "tradfri_control"

CONF_LINKS = "links"

# Fired on the event bus for every recognised button press, so automations can use it too.
EVENT_BUTTON = f"{DOMAIN}_button"
# Home Assistant's ZHA integration fires this for raw Zigbee commands from remotes.
ZHA_EVENT = "zha_event"

# Presses of one button reach some remotes twice, a millisecond apart (they send to two bound destinations).
DUPLICATE_WINDOW_S = 0.1
# Hold-to-repeat: how often to repeat, and the longest a hold may run if no release arrives.
REPEAT_INTERVAL_S = 0.35
REPEAT_MAX_S = 8.0

SIGNAL_BUTTON = f"{DOMAIN}_button_{{device_id}}"
SIGNAL_DEVICES_CHANGED = f"{DOMAIN}_devices_changed"

UNRECOGNIZED = "unrecognized"
