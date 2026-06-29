from __future__ import annotations

"""Number platform for Somfy PoE motor speed configuration.

This exposes speed tuning as slider entities in Home Assistant.
"""

import asyncio
import inspect
from typing import Any

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

try:
    from homeassistant.helpers.entity import DeviceInfo, EntityCategory
except Exception:
    from homeassistant.helpers.entity import DeviceInfo

    class EntityCategory:
        CONFIG = "config"

try:
    from homeassistant.helpers.update_coordinator import CoordinatorEntity
except Exception:
    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

from .const import DOMAIN

SPEED_KEYS = {
    "speed_up": "up",
    "speed_down": "down",
    "speed_slow": "slow",
}


def _safe_int(value: Any, default: int) -> int:
    """Convert a value to int safely, falling back to a default."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _speed_range(data: dict[str, Any]) -> tuple[int, int]:
    """Extract a valid min/max speed range from stored device data."""
    range_data = data.get("data").speed_ranges if data.get("data") else {}
    minimum = _safe_int(range_data.get("min"), 10)
    maximum = _safe_int(range_data.get("max"), 28)
    if maximum < minimum:
        minimum, maximum = maximum, minimum
    return minimum, maximum


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    """Set up speed configuration number entities for a Somfy device."""
    data = hass.data[DOMAIN][entry.entry_id]
    minimum, maximum = _speed_range(data)

    entities = [
        SomfySpeedNumber(entry.entry_id, data, NumberEntityDescription(key="speed_up", name="Speed Up", entity_category=EntityCategory.CONFIG), minimum, maximum),
        SomfySpeedNumber(entry.entry_id, data, NumberEntityDescription(key="speed_down", name="Speed Down", entity_category=EntityCategory.CONFIG), minimum, maximum),
        SomfySpeedNumber(entry.entry_id, data, NumberEntityDescription(key="speed_slow", name="Speed Slow", entity_category=EntityCategory.CONFIG), minimum, maximum),
    ]
    async_add_entities(entities, True)


class SomfySpeedNumber(CoordinatorEntity, NumberEntity):
    _attr_mode = NumberMode.SLIDER
    _attr_step = 1

    def __init__(
        self,
        entry_id: str,
        data: Any,
        description: NumberEntityDescription,
        minimum: int,
        maximum: int,
    ) -> None:
        super().__init__(data["coordinator"])
        self._entry_id = entry_id
        self._data = data
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_native_min_value = float(minimum)
        self._attr_native_max_value = float(maximum)

    @property
    def native_value(self) -> float | None:
        coordinator_data = self.coordinator.data or {}
        speeds = coordinator_data.get("speeds") if isinstance(coordinator_data, dict) else None
        if not isinstance(speeds, dict):
            return None
        value = speeds.get(SPEED_KEYS[self.entity_description.key])
        if value is None:
            return None
        return float(value)

    async def _async_delayed_refresh(self) -> None:
        await asyncio.sleep(1)
        await self.coordinator.async_request_refresh()

    async def async_set_native_value(self, value: float) -> None:
        target_value = int(value)
        coordinator_data = self.coordinator.data or {}
        speeds = dict(coordinator_data.get("speeds") or {})

        speeds["up"] = int(speeds.get("up", target_value))
        speeds["down"] = int(speeds.get("down", target_value))
        speeds["slow"] = int(speeds.get("slow", target_value))
        speeds[SPEED_KEYS[self.entity_description.key]] = target_value

        client = self._data["client"]
        method = getattr(client, "settings_speeds")
        if inspect.iscoroutinefunction(method):
            await method(speeds["up"], speeds["down"], speeds["slow"])
        else:
            await self.hass.async_add_executor_job(method, speeds["up"], speeds["down"], speeds["slow"])

        runtime_data = self._data.get("data")
        if runtime_data is not None:
            runtime_data.current_speeds = speeds

        if isinstance(coordinator_data, dict):
            coordinator_data["speeds"] = speeds

        self.hass.async_create_task(self._async_delayed_refresh())
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.data.get("info", {}) if self.coordinator.data else {}
        return DeviceInfo(identifiers={(DOMAIN, info.get("mac") or self._entry_id)}, name=info.get("name"))
