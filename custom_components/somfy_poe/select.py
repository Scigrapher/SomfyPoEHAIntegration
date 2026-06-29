from __future__ import annotations

"""Select platform for Somfy PoE ramp configuration."""

import asyncio
import inspect
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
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

RAMP_KEYS = {
    "ramp_softstartup": "softstartup",
    "ramp_softstartdown": "softstartdown",
    "ramp_softstopup": "softstopup",
    "ramp_softstopdown": "softstopdown",
}


def _safe_int(value: Any, default: int) -> int:
    """Safely parse a numeric ramp value, preserving a default on error."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _ramp_options(range_data: dict[str, Any]) -> list[str]:
    minimum = _safe_int(range_data.get("min"), 500)
    maximum = _safe_int(range_data.get("max"), 2500)
    default = _safe_int(range_data.get("default"), 1500)

    if maximum < minimum:
        minimum, maximum = maximum, minimum

    step = 100
    if minimum % 100 != 0 or maximum % 100 != 0 or default % 100 != 0:
        step = 1

    values = [str(v) for v in range(minimum, maximum + 1, step)]
    if str(default) not in values:
        values.append(str(default))
        values.sort(key=lambda item: int(item))
    return values


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    ranges = data.get("data").ramp_ranges if data.get("data") else {}
    options = _ramp_options(ranges)

    entities = [
        SomfyRampSelect(entry.entry_id, data, SelectEntityDescription(key="ramp_softstartup", name="Ramp Soft Start Up", entity_category=EntityCategory.CONFIG), options),
        SomfyRampSelect(entry.entry_id, data, SelectEntityDescription(key="ramp_softstartdown", name="Ramp Soft Start Down", entity_category=EntityCategory.CONFIG), options),
        SomfyRampSelect(entry.entry_id, data, SelectEntityDescription(key="ramp_softstopup", name="Ramp Soft Stop Up", entity_category=EntityCategory.CONFIG), options),
        SomfyRampSelect(entry.entry_id, data, SelectEntityDescription(key="ramp_softstopdown", name="Ramp Soft Stop Down", entity_category=EntityCategory.CONFIG), options),
    ]
    async_add_entities(entities, True)


class SomfyRampSelect(CoordinatorEntity, SelectEntity):
    def __init__(self, entry_id: str, data: Any, description: SelectEntityDescription, options: list[str]) -> None:
        super().__init__(data["coordinator"])
        self._entry_id = entry_id
        self._data = data
        self.entity_description = description
        self._attr_options = options
        self._attr_unique_id = f"{entry_id}_{description.key}"

    @property
    def current_option(self) -> str | None:
        coordinator_data = self.coordinator.data or {}
        ramps = coordinator_data.get("ramps") if isinstance(coordinator_data, dict) else None
        if not isinstance(ramps, dict):
            return None
        value = ramps.get(RAMP_KEYS[self.entity_description.key])
        if value is None:
            return None
        return str(int(value))

    async def _async_delayed_refresh(self) -> None:
        await asyncio.sleep(1)
        await self.coordinator.async_request_refresh()

    async def async_select_option(self, option: str) -> None:
        selected = int(option)
        coordinator_data = self.coordinator.data or {}
        ramps = dict(coordinator_data.get("ramps") or {})

        ramps["softstartup"] = int(ramps.get("softstartup", selected))
        ramps["softstartdown"] = int(ramps.get("softstartdown", selected))
        ramps["softstopup"] = int(ramps.get("softstopup", selected))
        ramps["softstopdown"] = int(ramps.get("softstopdown", selected))
        ramps[RAMP_KEYS[self.entity_description.key]] = selected

        client = self._data["client"]
        method = getattr(client, "settings_ramps")
        if inspect.iscoroutinefunction(method):
            await method(ramps["softstartup"], ramps["softstartdown"], ramps["softstopup"], ramps["softstopdown"])
        else:
            await self.hass.async_add_executor_job(
                method,
                ramps["softstartup"],
                ramps["softstartdown"],
                ramps["softstopup"],
                ramps["softstopdown"],
            )

        runtime_data = self._data.get("data")
        if runtime_data is not None:
            runtime_data.current_ramps = ramps

        if isinstance(coordinator_data, dict):
            coordinator_data["ramps"] = ramps

        self.hass.async_create_task(self._async_delayed_refresh())
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.data.get("info", {}) if self.coordinator.data else {}
        return DeviceInfo(identifiers={(DOMAIN, info.get("mac") or self._entry_id)}, name=info.get("name"))
