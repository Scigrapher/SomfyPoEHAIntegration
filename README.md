# SomfyShades

This repository contains a Home Assistant custom integration for Somfy PoE roller shade motors.

## What is included

- `custom_components/somfy_poe/` - the Home Assistant integration code.
- `somfy.py` - synchronous and asynchronous Somfy PoE HTTP client helpers.
- `somfy_udp.py` - standalone UDP/TCP controller for Somfy PoE motors.
- `process_har.py` - helper script to reduce HAR captures to minimal API calls.
- `tests/` - unit tests for the integration and client logic.

## How to use

1. Copy `custom_components/somfy_poe/` into `custom_components/` in your Home Assistant configuration.
2. Restart Home Assistant.
3. Add the integration from Settings &gt; Devices & Services &gt; Integrations.
4. Enter the Somfy PoE motor IP and PIN when prompted.

## Notes

- This integration communicates with Somfy devices over the local network.
- The client disables certificate verification for local self-signed devices.
- Protect your local network and do not publish actual PINs or IP addresses.

## Testing

Run tests with your Python environment configured, for example:

```bash
pytest
```

(Replace with the actual test command for your environment.)
