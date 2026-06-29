from __future__ import annotations

"""Switch platform for Somfy PoE LED state control."""

import inspect
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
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


LED_SWITCH = SwitchEntityDescription(
    key="led_state",
    name="LED State",
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SomfyLedStateSwitch(entry.entry_id, data, LED_SWITCH)], True)


class SomfyLedStateSwitch(CoordinatorEntity, SwitchEntity):
    def __init__(self, entry_id: str, data: Any, description: SwitchEntityDescription) -> None:
        super().__init__(data["coordinator"])
        self._entry_id = entry_id
        self._data = data
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        coord = self.coordinator.data if self.coordinator.data else {}
        if not isinstance(coord, dict):
            return None
        value = coord.get("led_state")
        if value is None:
            return None
        return bool(value)

    async def _set_led(self, state: bool) -> None:
        client = self._data["client"]
        method = getattr(client, "settings_led")
        if inspect.iscoroutinefunction(method):
            await method(state)
        else:
            await self.hass.async_add_executor_job(method, state)

        runtime_data = self._data.get("data")
        if runtime_data is not None:
            runtime_data.led_state = state

        coord = self.coordinator.data
        if isinstance(coord, dict):
            coord["led_state"] = state

        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_led(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_led(False)

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.data.get("info", {}) if self.coordinator.data else {}
        return DeviceInfo(identifiers={(DOMAIN, info.get("mac") or self._entry_id)}, name=info.get("name"))
