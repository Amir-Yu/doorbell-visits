"""Sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DoorbellConfigEntry
from .entity import CameraEntity, HouseEntity
from .house import House


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DoorbellConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    house = entry.runtime_data.house
    async_add_entities(
        [
            *(
                LastVisitSensor(tracker, "sensor", "last_visit")
                for tracker in entry.runtime_data.trackers
            ),
            *(PresenceSensor(house, person) for person in house.people),
            PeopleHomeSensor(house, "sensor", "people_home"),
            UnknownInsideSensor(house, "sensor", "unknown_inside_estimate"),
            CoverageSensor(house, "sensor", "coverage"),
        ]
    )


class LastVisitSensor(CameraEntity, SensorEntity):
    """Direction of the last accepted visit."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        "arriving",
        "leaving",
        "out_and_back",
        "came_and_left",
        "at_door",
        "passing",
        "unknown",
        "mixed",
    ]

    @property
    def native_value(self) -> str | None:
        visit = self.tracker.last_visit
        return visit["direction"] if visit else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.tracker.last_visit


class PresenceSensor(HouseEntity, SensorEntity):
    """home, away or unknown for one person."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["home", "away", "unknown"]

    def __init__(self, house: House, person: str) -> None:
        name = person.split(".", 1)[1]
        super().__init__(house, "sensor", "presence", f"{name}_presence")
        self.person = person
        state = house.hass.states.get(person)
        self._attr_translation_placeholders = {"person": state.name if state else name}

    @property
    def native_value(self) -> str:
        return self.house.status(self.person)["state"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self.house.status(self.person)
        del status["state"]
        return status


class PeopleHomeSensor(HouseEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        return len(self.house.presence.people_home(self.house.now()))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"people": self.house.presence.people_home(self.house.now())}


class UnknownInsideSensor(HouseEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        return self.house.presence.unknown_inside


class CoverageSensor(HouseEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["complete", "partial"]

    @property
    def native_value(self) -> str:
        return self.house.coverage

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "uncovered_entrance_used": self.house.presence.uncovered_entrance_used
        }
