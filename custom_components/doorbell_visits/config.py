"""Validation and defaults of the configurable lists."""

from __future__ import annotations

from collections.abc import Mapping

import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_CAMERA,
    CONF_CONTACT,
    CONF_DIRECTION_MODE,
    CONF_ENTERING_WHEN,
    CONF_ENTRANCES,
    CONF_NAME,
    CONF_PEOPLE,
    DEFAULT_ENTRANCES,
)

ENTRANCE = vol.Schema(
    {
        vol.Required(CONF_NAME): cv.string,
        vol.Optional(CONF_CAMERA, default=None): vol.Any(None, cv.string),
        vol.Optional(CONF_CONTACT, default=None): vol.Any(None, cv.entity_id),
        vol.Optional(CONF_DIRECTION_MODE, default="dx"): vol.In(["dx", "zones"]),
        vol.Optional(CONF_ENTERING_WHEN, default="dx_positive"): vol.In(
            ["dx_positive", "dx_negative"]
        ),
    }
)


def _unique_cameras(entrances: list[dict]) -> list[dict]:
    cameras = [e[CONF_CAMERA] for e in entrances if e[CONF_CAMERA]]
    if len(cameras) != len(set(cameras)):
        raise vol.Invalid("A camera can serve only one entrance")
    return entrances


ENTRANCES = vol.All([ENTRANCE], vol.Length(min=1), _unique_cameras)
PEOPLE = vol.Schema({cv.string: cv.entity_domain("person")})


def entrances(options: Mapping) -> list[dict]:
    return ENTRANCES(options.get(CONF_ENTRANCES, DEFAULT_ENTRANCES))


def default_people(hass: HomeAssistant) -> dict[str, str]:
    """Match face names to persons by their name."""
    return {state.name: state.entity_id for state in hass.states.async_all("person")}


def people(hass: HomeAssistant, options: Mapping) -> dict[str, str]:
    """Lower-case face name -> person entity."""
    mapping = options.get(CONF_PEOPLE) or default_people(hass)
    return {name.lower(): entity for name, entity in mapping.items()}
