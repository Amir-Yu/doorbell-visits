"""Doorbell Visits: visits and presence from Frigate person events."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from . import actions
from .const import CONF_CAMERA, CONF_FRIGATE_URL, DOMAIN
from .frigate import FrigateClient
from .house import House
from .tracker import VisitTracker

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class Runtime:
    house: House
    trackers: list[VisitTracker]


type DoorbellConfigEntry = ConfigEntry[Runtime]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    actions.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DoorbellConfigEntry) -> bool:
    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("The MQTT integration is not available")
    client = FrigateClient(hass, entry.data[CONF_FRIGATE_URL])
    house = House(hass, entry)
    # The house listens before any tracker can publish a visit
    await house.async_start()
    trackers = [
        VisitTracker(hass, entry, client, entrance)
        for entrance in house.entrances
        if entrance[CONF_CAMERA]
    ]
    for tracker in trackers:
        await tracker.async_start()
        entry.async_on_unload(tracker.async_stop)
    entry.runtime_data = Runtime(house, trackers)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: DoorbellConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: DoorbellConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.house.async_stop()
    return unloaded
