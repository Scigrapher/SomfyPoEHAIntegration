from __future__ import annotations

"""Home Assistant integration for Somfy PoE motors.

This module sets up the Somfy PoE integration, manages device polling,
registers services, and keeps runtime state for each configured motor.
"""

import asyncio
from datetime import timedelta
import inspect
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

try:
    import voluptuous as vol
except Exception:  # pragma: no cover - voluptuous may not be available in test env
    class _VolShim:
        def Schema(self, _schema):
            return lambda data: data

        def Optional(self, key, default=None):
            return key

        def Required(self, key):
            return key

        def Any(self, *args):
            return lambda value: value

    vol = _VolShim()

from .const import (
    CONF_LED_STATE,
    CONF_RAMP_SOFTSTARTDOWN,
    CONF_RAMP_SOFTSTARTUP,
    CONF_RAMP_SOFTSTOPDOWN,
    CONF_RAMP_SOFTSTOPUP,
    CONF_SCAN_INTERVAL,
    CONF_SPEED_DOWN,
    CONF_SPEED_SLOW,
    CONF_SPEED_UP,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
    SERVICE_ENDLIMIT_RESET,
    SERVICE_FACTORY_RESET,
    SERVICE_SET_ENDLIMITS,
    SERVICE_SET_LED,
    SERVICE_SET_NAME,
    SERVICE_SET_POSITION,
    SERVICE_SET_RAMPS,
    SERVICE_SET_SPEEDS,
    SERVICE_START_MOVE,
    SERVICE_STOP_MOVE,
)

_LOGGER = logging.getLogger(__name__)

MOVING_SCAN_INTERVAL = 1

SCHEMA_SET_ENDLIMITS = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
        vol.Optional("endlimit", default="up"): str,
        vol.Optional("mode", default="atcurrentposition"): str,
        vol.Optional("wink", default=False): bool,
    }
)

SCHEMA_SET_SPEEDS = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
        vol.Required("up"): int,
        vol.Required("down"): int,
        vol.Required("slow"): int,
    }
)

SCHEMA_SET_RAMPS = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
        vol.Required("softstartup"): int,
        vol.Required("softstartdown"): int,
        vol.Required("softstopup"): int,
        vol.Required("softstopdown"): int,
    }
)

SCHEMA_SET_NAME = vol.Schema(
    {
        vol.Required("name"): str,
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
    }
)

SCHEMA_SET_LED = vol.Schema(
    {
        vol.Required("state"): bool,
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
    }
)

SCHEMA_FACTORY_RESET = vol.Schema(
    {
        vol.Optional("value", default="all"): str,
        vol.Optional("wink", default=False): bool,
        vol.Optional("entity_id"): vol.Any(str, [str]),
    }
)

SCHEMA_ENDLIMIT_RESET = vol.Schema(
    {
        vol.Optional("endlimit", default="up"): str,
        vol.Optional("wink", default=False): bool,
        vol.Optional("entity_id"): vol.Any(str, [str]),
    }
)

SCHEMA_SET_POSITION = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
        vol.Required("position"): int,
    }
)

SCHEMA_START_MOVE = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
        vol.Optional("direction", default="up"): str,
    }
)

SCHEMA_STOP_MOVE = vol.Schema(
    {
        vol.Optional("entity_id"): vol.Any(str, [str]),
        vol.Optional("device_id"): vol.Any(str, [str]),
        vol.Optional("ip"): str,
        vol.Optional("entry_id"): str,
    }
)


class SomfyData:
    """Holder for motor client and last data."""

    def __init__(self, motor: Any) -> None:
        self.motor = motor
        self.info: dict[str, Any] = {}
        self.position: int | float | None = None
        self.position_response: dict[str, Any] | None = None
        self.speed_ranges: dict[str, Any] = {}
        self.ramp_ranges: dict[str, Any] = {}
        self.current_speeds: dict[str, int] | None = None
        self.current_ramps: dict[str, int] | None = None
        self.led_state: bool | None = None


def _extract_position_status(payload: Any) -> str | None:
    if payload is None or isinstance(payload, bool):
        return None
    if isinstance(payload, dict):
        status = payload.get("status")
        if isinstance(status, str):
            return status
        for key in ("position", "pct", "value"):
            nested = payload.get(key)
            if isinstance(nested, dict):
                nested_status = _extract_position_status(nested)
                if nested_status is not None:
                    return nested_status
    return None


def _extract_position(payload: Any) -> int | float | None:
    if payload is None or isinstance(payload, bool):
        return None
    if isinstance(payload, (int, float)):
        return payload
    if not isinstance(payload, dict):
        return None

    value = payload.get("position")
    if value is None:
        value = payload.get("pct")
    if value is None:
        value = payload.get("value")

    if isinstance(value, dict):
        return _extract_position(value)
    if isinstance(value, (int, float)):
        return value
    return None


def _is_motion_status(status: str | None) -> bool:
    """Return True for Somfy status values that indicate active motion."""
    if not isinstance(status, str):
        return False
    normalized = status.strip().lower()
    return normalized in {"moving", "running"}


async def _call_client(hass: HomeAssistant, client: Any, method_name: str, *args: Any) -> Any:
    """Call a client method using async or executor execution as needed."""
    method = getattr(client, method_name)
    if inspect.iscoroutinefunction(method):
        return await method(*args)
    return await hass.async_add_executor_job(method, *args)


def _parse_tuning_dict(payload: Any, key: str) -> dict[str, int] | None:
    if not isinstance(payload, dict):
        return None

    values = payload.get(key)
    if not isinstance(values, dict):
        return None

    parsed: dict[str, int] = {}
    for item_key, item_value in values.items():
        try:
            parsed[item_key] = int(float(item_value))
        except (TypeError, ValueError):
            continue

    return parsed or None


async def _refresh_tuning_values(hass: HomeAssistant, client: Any, runtime_data: SomfyData) -> None:
    if hasattr(client, "status_speeds"):
        try:
            response = await _call_client(hass, client, "status_speeds")
            parsed = _parse_tuning_dict(response, "speeds")
            if parsed is not None:
                runtime_data.current_speeds = parsed
        except Exception as exc:  # pylint: disable=broad-except
            _LOGGER.debug("Somfy status_speeds failed for refresh: %s", exc)

    if hasattr(client, "status_ramps"):
        try:
            response = await _call_client(hass, client, "status_ramps")
            parsed = _parse_tuning_dict(response, "ramps")
            if parsed is not None:
                runtime_data.current_ramps = parsed
        except Exception as exc:  # pylint: disable=broad-except
            _LOGGER.debug("Somfy status_ramps failed for refresh: %s", exc)


async def _async_delayed_refresh(coordinator: DataUpdateCoordinator, delay: float = 1.0) -> None:
    await asyncio.sleep(delay)
    await coordinator.async_request_refresh()


def _service_targets_from_entity_ids(hass: HomeAssistant, entity_ids: list[str]) -> set[str]:
    targets: set[str] = set()
    registry = er.async_get(hass)
    for entity_id in entity_ids:
        entity = registry.async_get(entity_id)
        if entity and getattr(entity, "config_entry_id", None):
            targets.add(entity.config_entry_id)
    return targets


def _service_targets_from_device_ids(hass: HomeAssistant, device_ids: list[str]) -> set[str]:
    """Get config entry IDs that correspond to requested device IDs."""
    targets: set[str] = set()
    registry = dr.async_get(hass)
    for device_id in device_ids:
        device = registry.async_get(device_id)
        if device and getattr(device, "config_entries", None):
            for config_entry_id in device.config_entries:
                targets.add(config_entry_id)
    return targets


def _all_entry_ids(hass: HomeAssistant) -> set[str]:
    """Return all configured Somfy entry IDs for the current hass instance."""
    return {entry_id for entry_id in hass.data.get(DOMAIN, {}) if entry_id != "_services_registered"}


def _normalize_ids(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _resolve_entry_ids(hass: HomeAssistant, call_data: dict[str, Any]) -> set[str]:
    targets: set[str] = set()

    targets |= _service_targets_from_entity_ids(hass, _normalize_ids(call_data.get("entity_id")))
    targets |= _service_targets_from_device_ids(hass, _normalize_ids(call_data.get("device_id")))

    ip = call_data.get("ip")
    if ip:
        for entry_id, value in hass.data.get(DOMAIN, {}).items():
            if entry_id == "_services_registered":
                continue
            client = value.get("client")
            if client and ip in getattr(client, "base_url", ""):
                targets.add(entry_id)

    direct_entry_id = call_data.get("entry_id")
    if direct_entry_id:
        targets.add(direct_entry_id)

    if not targets:
        targets |= _all_entry_ids(hass)

    return targets


async def _register_services(hass: HomeAssistant) -> None:
    """Register Somfy services with Home Assistant.

    Services are only registered once per Home Assistant instance.
    """
    if hass.data.get(DOMAIN, {}).get("_services_registered"):
        return

    async def async_handle_service(call: Any) -> None:
        entry_ids = _resolve_entry_ids(hass, call.data)

        for entry_id in entry_ids:
            if entry_id not in hass.data.get(DOMAIN, {}):
                continue

            entry_data = hass.data[DOMAIN][entry_id]
            client = entry_data["client"]
            runtime_data = entry_data.get("data")

            if call.service == SERVICE_SET_ENDLIMITS:
                await _call_client(
                    hass,
                    client,
                    "settings_endlimit",
                    call.data.get("endlimit", "up"),
                    call.data.get("mode", "atcurrentposition"),
                    call.data.get("wink", False),
                )
            elif call.service == SERVICE_SET_SPEEDS:
                up = int(call.data.get("up"))
                down = int(call.data.get("down"))
                slow = int(call.data.get("slow"))
                await _call_client(
                    hass,
                    client,
                    "settings_speeds",
                    up,
                    down,
                    slow,
                )
                if runtime_data is not None:
                    runtime_data.current_speeds = {"up": up, "down": down, "slow": slow}
                hass.async_create_task(_async_delayed_refresh(entry_data["coordinator"], 1.0))
            elif call.service == SERVICE_SET_RAMPS:
                softstartup = int(call.data.get("softstartup"))
                softstartdown = int(call.data.get("softstartdown"))
                softstopup = int(call.data.get("softstopup"))
                softstopdown = int(call.data.get("softstopdown"))
                await _call_client(
                    hass,
                    client,
                    "settings_ramps",
                    softstartup,
                    softstartdown,
                    softstopup,
                    softstopdown,
                )
                if runtime_data is not None:
                    runtime_data.current_ramps = {
                        "softstartup": softstartup,
                        "softstartdown": softstartdown,
                        "softstopup": softstopup,
                        "softstopdown": softstopdown,
                    }
                hass.async_create_task(_async_delayed_refresh(entry_data["coordinator"], 1.0))
            elif call.service == SERVICE_SET_NAME:
                await _call_client(hass, client, "settings_name", call.data.get("name"))
            elif call.service == SERVICE_SET_LED:
                state = bool(call.data.get("state", True))
                await _call_client(hass, client, "settings_led", state)
                if runtime_data is not None:
                    runtime_data.led_state = state
            elif call.service == SERVICE_FACTORY_RESET:
                await _call_client(
                    hass,
                    client,
                    "settings_backtofactory",
                    call.data.get("value", "all"),
                    call.data.get("wink", False),
                )
            elif call.service == SERVICE_ENDLIMIT_RESET:
                await _call_client(
                    hass,
                    client,
                    "settings_endlimit",
                    call.data.get("endlimit", "up"),
                    "atcurrentposition",
                    call.data.get("wink", False),
                )
            elif call.service == SERVICE_SET_POSITION:
                await _call_client(hass, client, "move_to", int(call.data.get("position")))
            elif call.service == SERVICE_START_MOVE:
                direction = call.data.get("direction", "up")
                if direction == "down":
                    await _call_client(hass, client, "move_down")
                else:
                    await _call_client(hass, client, "move_up")
            elif call.service == SERVICE_STOP_MOVE:
                await _call_client(hass, client, "move_stop")

            if call.service in {SERVICE_SET_POSITION, SERVICE_START_MOVE}:
                coordinator = entry_data["coordinator"]
                coordinator.update_interval = timedelta(seconds=MOVING_SCAN_INTERVAL)
                await coordinator.async_request_refresh()
            elif call.service == SERVICE_STOP_MOVE:
                await entry_data["coordinator"].async_request_refresh()

    hass.services.async_register(DOMAIN, SERVICE_SET_ENDLIMITS, async_handle_service, schema=SCHEMA_SET_ENDLIMITS)
    hass.services.async_register(DOMAIN, SERVICE_SET_SPEEDS, async_handle_service, schema=SCHEMA_SET_SPEEDS)
    hass.services.async_register(DOMAIN, SERVICE_SET_RAMPS, async_handle_service, schema=SCHEMA_SET_RAMPS)
    hass.services.async_register(DOMAIN, SERVICE_SET_NAME, async_handle_service, schema=SCHEMA_SET_NAME)
    hass.services.async_register(DOMAIN, SERVICE_SET_LED, async_handle_service, schema=SCHEMA_SET_LED)
    hass.services.async_register(DOMAIN, SERVICE_FACTORY_RESET, async_handle_service, schema=SCHEMA_FACTORY_RESET)
    hass.services.async_register(DOMAIN, SERVICE_ENDLIMIT_RESET, async_handle_service, schema=SCHEMA_ENDLIMIT_RESET)
    hass.services.async_register(DOMAIN, SERVICE_SET_POSITION, async_handle_service, schema=SCHEMA_SET_POSITION)
    hass.services.async_register(DOMAIN, SERVICE_START_MOVE, async_handle_service, schema=SCHEMA_START_MOVE)
    hass.services.async_register(DOMAIN, SERVICE_STOP_MOVE, async_handle_service, schema=SCHEMA_STOP_MOVE)
    hass.data.setdefault(DOMAIN, {})["_services_registered"] = True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Somfy PoE from a config entry."""
    from . import somfy as somfymod

    ip = entry.data.get("ip")
    pin = entry.data.get("pin")

    if getattr(somfymod, "_HAS_AIOHTTP", False) and hasattr(somfymod, "AsyncSomfyPoEMotor"):
        client = somfymod.AsyncSomfyPoEMotor(ip_address=ip, pin_code=pin)
    else:
        client = await hass.async_add_executor_job(somfymod.SomfyPoEMotor, ip, pin)

    runtime_data = SomfyData(client)
    scan_interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

    coordinator: DataUpdateCoordinator

    async def _apply_device_options() -> None:
        options = entry.options or {}

        speed_keys = (CONF_SPEED_UP, CONF_SPEED_DOWN, CONF_SPEED_SLOW)
        if all(k in options for k in speed_keys):
            await _call_client(
                hass,
                client,
                "settings_speeds",
                int(options[CONF_SPEED_UP]),
                int(options[CONF_SPEED_DOWN]),
                int(options[CONF_SPEED_SLOW]),
            )

        ramp_keys = (
            CONF_RAMP_SOFTSTARTUP,
            CONF_RAMP_SOFTSTARTDOWN,
            CONF_RAMP_SOFTSTOPUP,
            CONF_RAMP_SOFTSTOPDOWN,
        )
        if all(k in options for k in ramp_keys):
            await _call_client(
                hass,
                client,
                "settings_ramps",
                int(options[CONF_RAMP_SOFTSTARTUP]),
                int(options[CONF_RAMP_SOFTSTARTDOWN]),
                int(options[CONF_RAMP_SOFTSTOPUP]),
                int(options[CONF_RAMP_SOFTSTOPDOWN]),
            )

        if CONF_LED_STATE in options:
            await _call_client(hass, client, "settings_led", bool(options[CONF_LED_STATE]))

    async def _load_device_configuration() -> None:
        options = entry.options or {}

        if hasattr(client, "status_speeds_range"):
            try:
                response = await _call_client(hass, client, "status_speeds_range")
                if isinstance(response, dict):
                    runtime_data.speed_ranges = dict(response.get("speeds_range") or {})
            except Exception as exc:  # pylint: disable=broad-except
                _LOGGER.debug("Somfy status_speeds_range failed for %s: %s", entry.entry_id, exc)

        if hasattr(client, "status_ramps_range"):
            try:
                response = await _call_client(hass, client, "status_ramps_range")
                if isinstance(response, dict):
                    runtime_data.ramp_ranges = dict(response.get("ramps_range") or {})
            except Exception as exc:  # pylint: disable=broad-except
                _LOGGER.debug("Somfy status_ramps_range failed for %s: %s", entry.entry_id, exc)

        await _refresh_tuning_values(hass, client, runtime_data)

        speed_keys = (CONF_SPEED_UP, CONF_SPEED_DOWN, CONF_SPEED_SLOW)
        if all(k in options for k in speed_keys):
            runtime_data.current_speeds = {
                "up": int(options[CONF_SPEED_UP]),
                "down": int(options[CONF_SPEED_DOWN]),
                "slow": int(options[CONF_SPEED_SLOW]),
            }
        else:
            minimum = int(float(runtime_data.speed_ranges.get("min", 10)))
            maximum = int(float(runtime_data.speed_ranges.get("max", 28)))
            default = int(float(runtime_data.speed_ranges.get("default", minimum)))
            default_slow = int(float(runtime_data.speed_ranges.get("default_slow", default)))
            default = max(minimum, min(maximum, default))
            default_slow = max(minimum, min(maximum, default_slow))
            runtime_data.current_speeds = {
                "up": default,
                "down": default,
                "slow": default_slow,
            }

        ramp_keys = (
            CONF_RAMP_SOFTSTARTUP,
            CONF_RAMP_SOFTSTARTDOWN,
            CONF_RAMP_SOFTSTOPUP,
            CONF_RAMP_SOFTSTOPDOWN,
        )
        if all(k in options for k in ramp_keys):
            runtime_data.current_ramps = {
                "softstartup": int(options[CONF_RAMP_SOFTSTARTUP]),
                "softstartdown": int(options[CONF_RAMP_SOFTSTARTDOWN]),
                "softstopup": int(options[CONF_RAMP_SOFTSTOPUP]),
                "softstopdown": int(options[CONF_RAMP_SOFTSTOPDOWN]),
            }
        else:
            minimum = int(float(runtime_data.ramp_ranges.get("min", 500)))
            maximum = int(float(runtime_data.ramp_ranges.get("max", 2500)))
            default = int(float(runtime_data.ramp_ranges.get("default", minimum)))
            default = max(minimum, min(maximum, default))
            runtime_data.current_ramps = {
                "softstartup": default,
                "softstartdown": default,
                "softstopup": default,
                "softstopdown": default,
            }

        if CONF_LED_STATE in options:
            runtime_data.led_state = bool(options[CONF_LED_STATE])

    async def async_update_data() -> dict[str, Any]:
        info = runtime_data.info

        position_response = None
        if hasattr(client, "status_position"):
            try:
                position_response = await _call_client(hass, client, "status_position")
            except Exception as exc:  # pylint: disable=broad-except
                _LOGGER.debug("Somfy poll status.position failed for %s: %s", entry.entry_id, exc)

        if position_response is None and runtime_data.position_response is not None:
            position_response = runtime_data.position_response

        status = _extract_position_status(position_response)
        moving = _is_motion_status(status)

        if not moving or not runtime_data.info:
            try:
                info = await _call_client(hass, client, "status_info")
            except Exception as exc:  # pylint: disable=broad-except
                if runtime_data.info:
                    info = runtime_data.info
                else:
                    raise UpdateFailed(exc)

        position = _extract_position(position_response)
        if position is None and runtime_data.position is not None:
            position = runtime_data.position

        runtime_data.info = info or {}
        runtime_data.position = position
        runtime_data.position_response = position_response

        await _refresh_tuning_values(hass, client, runtime_data)

        # Fetch IPv4 address if supported
        ipv4 = None
        if hasattr(client, "status_ipv4"):
            try:
                resp = await _call_client(hass, client, "status_ipv4")
                if isinstance(resp, dict):
                    ipv4 = resp.get("ipv4")
            except Exception as exc:  # pylint: disable=broad-except
                _LOGGER.debug("Somfy status_ipv4 failed for %s: %s", entry.entry_id, exc)

        # Fetch endlimits if supported
        endlimits = None
        if hasattr(client, "status_endlimit"):
            try:
                resp = await _call_client(hass, client, "status_endlimit")
                if isinstance(resp, dict):
                    endlimits = resp.get("endlimits")
            except Exception as exc:  # pylint: disable=broad-except
                _LOGGER.debug("Somfy status_endlimit failed for %s: %s", entry.entry_id, exc)

        coordinator.update_interval = timedelta(seconds=MOVING_SCAN_INTERVAL if moving else scan_interval)

        return {
            "info": runtime_data.info,
            "position": position,
            "position_response": position_response,
            "speeds": runtime_data.current_speeds,
            "ramps": runtime_data.current_ramps,
            "led_state": runtime_data.led_state,
            "speeds_range": runtime_data.speed_ranges,
            "ramps_range": runtime_data.ramp_ranges,
            "ipv4": ipv4,
            "endlimits": endlimits,
        }

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"{DOMAIN}_{entry.entry_id}",
        update_method=async_update_data,
        update_interval=timedelta(seconds=scan_interval),
    )

    try:
        await _load_device_configuration()
    except Exception as exc:  # pylint: disable=broad-except
        _LOGGER.warning("Failed to load Somfy device ranges for %s: %s", entry.entry_id, exc)

    try:
        await coordinator.async_refresh()
    except UpdateFailed as exc:
        _LOGGER.error("Error fetching %s data: %s", entry.unique_id or entry.entry_id, exc)

    try:
        await _apply_device_options()
    except Exception as exc:  # pylint: disable=broad-except
        _LOGGER.warning("Failed to apply Somfy device options for %s: %s", entry.entry_id, exc)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "coordinator": coordinator,
        "client": client,
        "data": runtime_data,
        "entry": entry,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if DOMAIN in hass.data and entry.entry_id in hass.data[DOMAIN]:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return True
