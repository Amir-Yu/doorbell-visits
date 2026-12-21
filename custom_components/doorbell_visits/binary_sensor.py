"""Binary sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DoorbellConfigEntry
from .entity import CameraEntity, HouseEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DoorbellConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [
            *(
                VisitInProgress(tracker, "binary_sensor", "visit_in_progress")
                for tracker in entry.runtime_data.trackers
            ),
            HouseEmpty(entry.runtime_data.house, "binary_sensor", "house_empty"),
        ]
    )


class VisitInProgress(CameraEntity, BinarySensorEntity):
    """On while someone is in front of the door."""

    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY

    @property
    def is_on(self) -> bool:
        return self.tracker.in_progress


class HouseEmpty(HouseEntity, BinarySensorEntity):
    """Everyone away and nobody unknown inside. Not for security decisions."""

    @property
    def is_on(self) -> bool:
        return self.house.presence.house_empty(self.house.now())
