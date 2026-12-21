"""The integration's actions."""

from __future__ import annotations

import asyncio

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import message
from .const import CONF_CAMERA, DOMAIN, SIGNAL_VISIT

TEXT = vol.Any(None, cv.string)

GET_VISITS = vol.Schema(
    {
        vol.Optional(CONF_CAMERA): cv.string,
        vol.Optional("limit", default=20): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=300)
        ),
        vol.Optional("include_rejected", default=True): cv.boolean,
    }
)
COMPOSE = vol.Schema(
    {
        vol.Required("visit_id"): cv.string,
        vol.Optional("person_visible", default=True): cv.boolean,
        vol.Optional("who", default=""): TEXT,
        vol.Optional("detail", default=""): TEXT,
        vol.Optional("timeout", default=120): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=300)
        ),
    }
)
SET_PRESENCE = vol.Schema(
    {
        vol.Required("person"): cv.entity_domain("person"),
        vol.Required("state"): vol.In(["home", "away"]),
    }
)


def _runtime(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("Doorbell Visits is not set up")
    return entries[0].runtime_data


def _visits(hass: HomeAssistant) -> list[dict]:
    return [v for tracker in _runtime(hass).trackers for v in tracker.visits]


async def _wait_for_visit(
    hass: HomeAssistant, visit_id: str, timeout: float
) -> dict | None:
    """Return the visit once it is stored, waiting if it is still open."""
    stored = next((v for v in _visits(hass) if v["visit_id"] == visit_id), None)
    if stored:
        return stored
    future: asyncio.Future[dict] = hass.loop.create_future()

    @callback
    def on_visit(visit: dict) -> None:
        if visit["visit_id"] == visit_id and not future.done():
            future.set_result(visit)

    unsubscribe = async_dispatcher_connect(hass, SIGNAL_VISIT, on_visit)
    try:
        async with asyncio.timeout(timeout):
            return await future
    except TimeoutError:
        return None
    finally:
        unsubscribe()


@callback
def async_register(hass: HomeAssistant) -> None:
    async def get_visits(call: ServiceCall) -> ServiceResponse:
        visits = [
            visit
            for visit in _visits(hass)
            if call.data.get(CONF_CAMERA) in (None, visit["camera"])
            and (call.data["include_rejected"] or "rejected" not in visit)
        ]
        visits.sort(key=lambda v: v["start"])
        return {"visits": visits[-call.data["limit"] :]}

    async def compose_notification(call: ServiceCall) -> ServiceResponse:
        visit = await _wait_for_visit(
            hass, call.data["visit_id"], call.data["timeout"]
        )
        if visit is None or "rejected" in visit:
            return {
                "found": False,
                "reason": visit["rejected"] if visit else "timeout",
            }
        text = message.compose(
            visit,
            person_visible=call.data["person_visible"],
            who=call.data["who"],
            detail=call.data["detail"],
        )
        return {
            "found": True,
            **text,
            "direction": visit["direction"],
            "names": visit["names"],
            "best_event_id": visit["best_event_id"],
            "image_path": visit["image_path"],
        }

    async def set_presence(call: ServiceCall) -> None:
        house = _runtime(hass).house
        if call.data["person"] not in house.people:
            raise ServiceValidationError("This person is not in the people mapping")
        house.presence.manual(
            call.data["person"], call.data["state"] == "home", house.now()
        )
        house.update()

    async def reset_unknown(call: ServiceCall) -> None:
        house = _runtime(hass).house
        house.presence.reset_unknown()
        house.update()

    for name, handler, schema, response in (
        ("get_visits", get_visits, GET_VISITS, SupportsResponse.ONLY),
        ("compose_notification", compose_notification, COMPOSE, SupportsResponse.ONLY),
        ("set_presence", set_presence, SET_PRESENCE, SupportsResponse.NONE),
        ("reset_unknown_estimate", reset_unknown, None, SupportsResponse.NONE),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=response
        )
