from __future__ import annotations

"""Sensor platform for Somfy PoE device reporting.

This file exposes device state such as position, firmware version,
end limits, and IP address as Home Assistant sensors.
"""

from typing import Any, List
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation as DecimalInvalidOperation
from functools import cached_property

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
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

_LOGGER = logging.getLogger(__name__)


SENSOR_POSITION = SensorEntityDescription(key="position", name="Position", native_unit_of_measurement="%", entity_registry_enabled_default=True)
SENSOR_FIRMWARE = SensorEntityDescription(key="firmware", name="Firmware", entity_registry_enabled_default=False)
SENSOR_ENDLIMITS_UP = SensorEntityDescription(key="endlimit_up", name="End Limit Up", entity_registry_enabled_default=False)
SENSOR_ENDLIMITS_DOWN = SensorEntityDescription(key="endlimit_down", name="End Limit Down", entity_registry_enabled_default=False)
SENSOR_IPV4 = SensorEntityDescription(key="ipv4", name="IP Address", entity_registry_enabled_default=False)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    sensors: List[SensorEntity] = [
        SomfySensor(entry.entry_id, data, SENSOR_POSITION),
        SomfySensor(entry.entry_id, data, SENSOR_FIRMWARE),
        SomfySensor(entry.entry_id, data, SENSOR_ENDLIMITS_UP),
        SomfySensor(entry.entry_id, data, SENSOR_ENDLIMITS_DOWN),
        SomfySensor(entry.entry_id, data, SENSOR_IPV4),
    ]
    async_add_entities(sensors, True)


class SomfySensor(CoordinatorEntity, SensorEntity):
    def __init__(self, entry_id: str, data: Any, description: SensorEntityDescription) -> None:
        super().__init__(data["coordinator"])
        self._entry_id = entry_id
        self._data = data
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"

    @property
    def native_value(self) -> Any | date | datetime | Decimal:
        desc = self.entity_description.key
        coord = self.coordinator.data if self.coordinator.data else {}
        info = coord.get("info", {}) if isinstance(coord, dict) else {}
        value = None
        if desc == "position":
            pos = coord.get("position")
            if pos is None:
                value = None
            elif isinstance(pos, dict):
                p = pos.get("position")
                if p is None:
                    p = pos.get("pct")
                if p is None:
                    p = pos.get("value")
                if isinstance(p, dict):
                    nested = p.get("position")
                    if nested is None:
                        nested = p.get("pct")
                    if nested is None:
                        nested = p.get("value")
                    p = nested
                value = p
            else:
                value = pos
            # Convert from shade convention (0=open, 100=closed) to HA convention (100=open, 0=closed)
            if value is not None:
                try:
                    value = 100 - int(value)
                except (TypeError, ValueError):
                    pass
        elif desc == "firmware":
            value = info.get("firmware")
        elif desc == "endlimit_up":
            end = coord.get("endlimits") or info.get("endlimits")
            if isinstance(end, dict):
                value = end.get("up")
            else:
                value = None
        elif desc == "endlimit_down":
            end = coord.get("endlimits") or info.get("endlimits")
            if isinstance(end, dict):
                value = end.get("down")
            else:
                value = None
        elif desc == "ipv4":
            value = coord.get("ipv4")
            if isinstance(value, dict):
                value = value.get("ipaddress")

        _LOGGER.debug(
            "Somfy sensor update entry=%s sensor=%s value=%s",
            self._entry_id,
            desc,
            value,
        )
        return value

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.data.get("info", {}) if self.coordinator.data else {}
        return DeviceInfo(identifiers={(DOMAIN, info.get("mac") or self._entry_id)}, name=info.get("name"))

