"""Constants used throughout the Somfy PoE Home Assistant integration."""

DOMAIN = "somfy_poe"
PLATFORMS = ["cover", "sensor", "number", "select", "switch"]
DEFAULT_NAME = "Somfy PoE Motor"
DEFAULT_SCAN_INTERVAL = 300

# Config entry options keys
CONF_SCAN_INTERVAL = "scan_interval"
CONF_SPEED_UP = "speed_up"
CONF_SPEED_DOWN = "speed_down"
CONF_SPEED_SLOW = "speed_slow"
CONF_RAMP_SOFTSTARTUP = "ramp_softstartup"
CONF_RAMP_SOFTSTARTDOWN = "ramp_softstartdown"
CONF_RAMP_SOFTSTOPUP = "ramp_softstopup"
CONF_RAMP_SOFTSTOPDOWN = "ramp_softstopdown"
CONF_LED_STATE = "led_state"

# Service names
SERVICE_SET_ENDLIMITS = "set_endlimits"
SERVICE_SET_SPEEDS = "set_speeds"
SERVICE_SET_RAMPS = "set_ramps"
SERVICE_SET_NAME = "set_name"
SERVICE_SET_LED = "set_led"
SERVICE_FACTORY_RESET = "factory_reset"
SERVICE_ENDLIMIT_RESET = "endlimit_reset"
SERVICE_SET_POSITION = "set_position"
SERVICE_START_MOVE = "start_move"
SERVICE_STOP_MOVE = "stop_move"

SERVICE_WINK = "wink"
SERVICE_MOVE_RELATIVE = "move_relative"
SERVICE_SET_DIRECTION = "set_direction"
SERVICE_SET_GROUP = "set_group"
