Somfy PoE Home Assistant Integration
===================================

This custom integration exposes Somfy PoE roller shade motors as covers and sensors in Home Assistant using the local web API.

Installation
------------
1. Copy the `somfy_poe` folder into your Home Assistant `custom_components` directory.
2. Restart Home Assistant.
3. Go to Settings -> Devices & Services -> Integrations -> Add Integration and search for "Somfy PoE".
4. Enter the IP address (include port if needed, e.g. `192.168.1.100:443`) and the motor PIN.

Capabilities
------------
- Adds a Cover entity that supports open, close, set position, and stop.
- Adds sensors for position (%) and firmware version.
- Stores device metadata (MAC, model, firmware) in the device registry when available.


Options
-------
- Polling interval (seconds) for status updates.
- Speed configuration (`up`, `down`, `slow`) applied to the motor on integration load/reload.
- Ramp configuration (`softstartup`, `softstartdown`, `softstopup`, `softstopdown`) applied to the motor on integration load/reload.
- LED state configuration (enabled/disabled) applied to the motor on integration load/reload.

Limitations
-----------
- This integration uses polling to fetch status. It communicates directly with the motor over the local network.

Troubleshooting
---------------
- Ensure the PIN is correct and the motor is reachable from the Home Assistant host.
- If using HTTPS with self-signed certs, this client disables certificate validation to work with local devices. Use network isolation to protect devices.


Services
--------
This integration exposes the following services in the `somfy_poe` domain.

### Targeting behavior

Every service accepts one or more optional targeting methods:

- `entity_id` — a cover entity or list of entities
- `device_id` — a device ID or list of device IDs
- `ip` — the motor IP address
- `entry_id` — the config entry ID

If more than one targeting method is supplied, they are combined. If no target is supplied, the service is applied to every loaded Somfy PoE entry.

### Common notes

- `entity_id` and `device_id` may be a single string or a list.
- `ip` should match the motor address stored by the integration; include the port if that is how the device is configured.
- `entry_id` is useful when calling services from scripts, automations, or developer tools and you already know the integration entry to target.

## Service reference

### `somfy_poe.set_endlimits`

**Description:** Set one end limit on the motor.

**Fields:**

- `endlimit` — which end limit to set. Default: `up`
- `mode` — end-limit mode to use. Default: `atcurrentposition`
- `wink` — blink the LED as confirmation. Default: `false`
- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Sends the motor end-limit configuration command to each targeted motor.
- If the motor client exposes a synchronous API, the integration runs it in the executor so Home Assistant stays responsive.
- Use this when you want to teach the motor where the open/close limits should be.

**Example:**

```yaml
service: somfy_poe.set_endlimits
data:
  entity_id: cover.living_room_shade
  endlimit: up
  mode: atcurrentposition
  wink: false
```

### `somfy_poe.set_speeds`

**Description:** Configure the motor speed parameters.

**Fields:**

- `up` — speed value for upward movement
- `down` — speed value for downward movement
- `slow` — slow-mode speed value
- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Applies the speed values to each targeted motor.
- All three numeric fields are required.
- Use this when tuning performance or matching the shade behavior to your installation.

**Example:**

```yaml
service: somfy_poe.set_speeds
data:
  entity_id: cover.living_room_shade
  up: 10
  down: 10
  slow: 5
```

### `somfy_poe.set_ramps`

**Description:** Configure ramp, soft-start, and soft-stop timings.

**Fields:**

- `softstartup` — soft-start time for upward movement
- `softstartdown` — soft-start time for downward movement
- `softstopup` — soft-stop time for upward movement
- `softstopdown` — soft-stop time for downward movement
- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Sends ramp timing values to each targeted motor.
- All four numeric fields are required.
- Use this to make starts/stops gentler or more abrupt.

**Example:**

```yaml
service: somfy_poe.set_ramps
data:
  entity_id: cover.living_room_shade
  softstartup: 1
  softstartdown: 2
  softstopup: 3
  softstopdown: 4
```

### `somfy_poe.set_name`

**Description:** Change the motor name.

**Fields:**

- `name` — new motor name. Required.
- `entity_id`, `device_id` — optional targets

**Behavior:**

- Renames the targeted motor(s).
- This service is intended for changing the device name stored on the motor itself.

**Example:**

```yaml
service: somfy_poe.set_name
data:
  entity_id: cover.living_room_shade
  name: Living Room Blind
```

### `somfy_poe.set_led`

**Description:** Enable or disable the motor LED.

**Fields:**

- `state` — `true` to enable the LED, `false` to disable it. Required.
- `entity_id`, `device_id` — optional targets

**Behavior:**

- Applies the LED state to each targeted motor.
- Useful when you want visual confirmation during setup or quieter operation afterward.

**Example:**

```yaml
service: somfy_poe.set_led
data:
  entity_id: cover.living_room_shade
  state: true
```

### `somfy_poe.factory_reset`

**Description:** Reset the motor to factory defaults or a selected subset.

**Fields:**

- `value` — what to reset. Default: `all`
- `wink` — blink the LED as confirmation. Default: `false`
- `entity_id` — optional target

**Behavior:**

- Performs the factory-reset style command supported by the motor.
- By default, the integration sends `all`.
- Use with care; this is a destructive maintenance action.

**Example:**

```yaml
service: somfy_poe.factory_reset
data:
  entity_id: cover.living_room_shade
  value: all
  wink: false
```

### `somfy_poe.endlimit_reset`

**Description:** Reset a single end limit to the current position.

**Fields:**

- `endlimit` — which limit to reset. Default: `up`
- `wink` — blink the LED as confirmation. Default: `false`
- `entity_id` — optional target

**Behavior:**

- A convenience service for recalibrating only one limit.
- Internally this maps to the motor end-limit command with the mode set to `atcurrentposition`.

**Example:**

```yaml
service: somfy_poe.endlimit_reset
data:
  entity_id: cover.living_room_shade
  endlimit: up
  wink: false
```

### `somfy_poe.set_position`

**Description:** Move the motor to an absolute position.

**Fields:**

- `position` — target percentage from `0` to `100`. Required.
- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Moves the shade to the requested position and stops there.
- This is the best choice for normal open/close positioning when you know the desired percentage.

**Example:**

```yaml
service: somfy_poe.set_position
data:
  entity_id: cover.living_room_shade
  position: 50
```

### `somfy_poe.start_move`

**Description:** Start continuous movement in one direction.

**Fields:**

- `direction` — direction to move. Default: `up`
- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Starts the motor moving continuously until another command stops it.
- Valid directions are `up` and `down`.
- Use this for jogging a shade briefly or for custom timed movement in automations.

**Example:**

```yaml
service: somfy_poe.start_move
data:
  entity_id: cover.living_room_shade
  direction: up
```

### `somfy_poe.stop_move`

**Description:** Stop continuous movement.

**Fields:**

- `entity_id`, `device_id`, `ip`, `entry_id` — optional targets

**Behavior:**

- Stops any ongoing movement for the targeted motor(s).
- Use this after `start_move` when you want to jog a shade for a fixed amount of time.

**Example:**

```yaml
service: somfy_poe.stop_move
data:
  entity_id: cover.living_room_shade
```

## Practical usage examples

### Jog a shade for a short duration

```yaml
alias: Jog living room shade up for 2 seconds
trigger:
  - platform: event
    event_type: manual_jog_up
action:
  - service: somfy_poe.start_move
    target:
      entity_id: cover.living_room_shade
    data:
      direction: up
  - delay: "00:00:02"
  - service: somfy_poe.stop_move
    target:
      entity_id: cover.living_room_shade
```

### Move to a specific position

```yaml
service: somfy_poe.set_position
target:
  entity_id: cover.living_room_shade
data:
  position: 50
```

### Target by device ID

```yaml
service: somfy_poe.start_move
data:
  device_id: a1b2c3d4e5f6
  direction: down
```

### Target by IP

```yaml
service: somfy_poe.stop_move
data:
  ip: 192.168.1.100
```

### Timed movement in a script

```yaml
sequence:
  - service: somfy_poe.start_move
    target:
      entity_id: cover.kitchen_shade
    data:
      direction: down
  - delay: "00:00:05"
  - service: somfy_poe.stop_move
    target:
      entity_id: cover.kitchen_shade
```

## Which service should I use?

- Use `set_position` for normal open/close-to-percent control.
- Use `start_move` and `stop_move` for manual jogging or timed movement.
- Use `set_endlimits` and `endlimit_reset` when calibrating the shade travel range.
- Use `set_speeds` and `set_ramps` for tuning motor behavior.
- Use `set_name` and `set_led` for device configuration.
- Use `factory_reset` only when you intentionally want to restore defaults.

## Notes

- Replace entity IDs, device IDs, and IPs with values from your Home Assistant instance.
- `entry_id` is helpful when scripting against a specific config entry.
- Service names are available in Home Assistant under the `somfy_poe` domain and can be called from automations, scripts, templates, and Developer Tools -> Services.

