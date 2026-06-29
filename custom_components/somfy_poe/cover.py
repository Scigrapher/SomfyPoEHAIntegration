from __future__ import annotations

"""Cover platform for Somfy PoE shades.

This module exposes the motor as a Home Assistant cover entity and translates
cover commands and position state between Home Assistant and the Somfy API.
"""

from datetime import timedelta
from typing import Any, cast
import logging

import asyncio
from homeassistant.components.cover import CoverDeviceClass, CoverEntity, CoverEntityFeature, CoverEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
try:
    from homeassistant.helpers.update_coordinator import CoordinatorEntity
except Exception:
    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

from .const import DOMAIN
import inspect

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    name = data["coordinator"].data.get("info", {}).get("name") or entry.title
    async_add_entities([SomfyPoECover(entry.entry_id, name, data)], True)


class SomfyPoECover(CoordinatorEntity, CoverEntity):
    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.SET_POSITION | CoverEntityFeature.STOP
    _attr_device_class = CoverDeviceClass.SHADE
    ENTITY_DESCRIPTION = CoverEntityDescription(key="somfy_cover", name="Somfy Cover")

    def __init__(self, entry_id: str, name: str, data: Any) -> None:
        # Initialize CoordinatorEntity
        super().__init__(data["coordinator"])
        # entity description
        self.entity_description = self.ENTITY_DESCRIPTION
        self._entry_id = entry_id
        self._name = name
        self._data = data
        # unique id per entry
        self._attr_unique_id = f"{entry_id}_cover"
        self._attr_name = name

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.data.get("info", {}) if self.coordinator.data else {}
        return DeviceInfo(
            identifiers={(DOMAIN, info.get("mac") or self._entry_id)},
            name=info.get("name"),
            manufacturer="Somfy",
            model=info.get("model"),
            sw_version=info.get("firmware"),
        )

    @staticmethod
    def _extract_raw_position(payload: Any) -> int | None:
        if payload is None or isinstance(payload, bool):
            return None
        if isinstance(payload, (int, float)):
            return int(payload)
        if not isinstance(payload, dict):
            return None

        for key in ("value", "position", "pct"):
            value = payload.get(key)
            if isinstance(value, dict):
                value = SomfyPoECover._extract_raw_position(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                value = int(value)
            else:
                value = None if value is None or isinstance(value, bool) else value

            if isinstance(value, int):
                return value

        return None

    def _position_payload(self) -> dict[str, Any] | None:
        if not self.coordinator.data:
            return None
        payload = self.coordinator.data.get("position_response")
        if payload is None:
            payload = self.coordinator.data.get("position")
        return payload if isinstance(payload, dict) else None

    def _position_status(self) -> str | None:
        payload = self._position_payload()
        if not payload:
            return None
        status = payload.get("status")
        if status is None:
            nested = payload.get("position")
            if isinstance(nested, dict):
                status = nested.get("status")
        return status if isinstance(status, str) else None

    def _position_direction(self) -> str | None:
        payload = self._position_payload()
        if not payload:
            return None
        direction = payload.get("direction")
        if direction is None:
            nested = payload.get("position")
            if isinstance(nested, dict):
                direction = nested.get("direction")
        return direction if isinstance(direction, str) else None

    @property
    def current_cover_position(self) -> int | None:
        raw_pos = self._extract_raw_position(self.coordinator.data.get("position") if self.coordinator.data else None)
        if raw_pos is None:
            return None
        return max(0, min(100, 100 - raw_pos))

    @property
    def is_closed(self) -> bool | None:
        pos = self.current_cover_position
        if pos is None:
            return None
        return pos == 0

    @property
    def is_opening(self) -> bool | None:
        status = self._position_status()
        if status is None:
            return None
        if status == "stopped":
            return False

        direction = self._position_direction() or ""
        direction = direction.lower()
        if "up" in direction or "open" in direction:
            return True
        if "down" in direction or "close" in direction:
            return False
        return None

    @property
    def is_closing(self) -> bool | None:
        status = self._position_status()
        if status is None:
            return None
        if status == "stopped":
            return False

        direction = self._position_direction() or ""
        direction = direction.lower()
        if "down" in direction or "close" in direction:
            return True
        if "up" in direction or "open" in direction:
            return False
        return None

    async def _start_fast_polling(self) -> None:
        """Switch to 1-second polling and immediately fetch + push an update."""
        await asyncio.sleep(1)  # It takes a bit before the motor starts
        coordinator = self._data["coordinator"]
        coordinator.update_interval = timedelta(seconds=1)
        await coordinator.async_request_refresh()

    async def async_open_cover(self, **kwargs) -> None:
        client = self._data["client"]
        if inspect.iscoroutinefunction(getattr(client, "move_up")):
            await client.move_up()
        else:
            await self.hass.async_add_executor_job(client.move_up)
        await self._start_fast_polling()

    async def async_close_cover(self, **kwargs) -> None:
        client = self._data["client"]
        if inspect.iscoroutinefunction(getattr(client, "move_down")):
            await client.move_down()
        else:
            await self.hass.async_add_executor_job(client.move_down)
        await self._start_fast_polling()

    async def async_set_cover_position(self, **kwargs) -> None:
        pos_val = kwargs.get("position")
        if pos_val is None:
            return
        position = int(cast(Any, pos_val))
        inverted_position = 100 - position
        client = self._data["client"]
        if inspect.iscoroutinefunction(getattr(client, "move_to")):
            await client.move_to(inverted_position)
        else:
            await self.hass.async_add_executor_job(client.move_to, inverted_position)
        await self._start_fast_polling()

    async def async_stop_cover(self, **kwargs) -> None:
        client = self._data["client"]
        if inspect.iscoroutinefunction(getattr(client, "move_stop")):
            await client.move_stop()
        else:
            await self.hass.async_add_executor_job(client.move_stop)


