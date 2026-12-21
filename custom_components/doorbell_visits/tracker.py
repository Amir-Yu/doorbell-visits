"""Follow Frigate person events for one camera and publish visits."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import analysis
from .const import (
    CONF_CAMERA,
    CONF_DIRECTION_MODE,
    CONF_ENTERING_WHEN,
    CONF_MIN_AREA,
    CONF_NAME,
    CONF_NIGHT_END,
    CONF_NIGHT_START,
    DEFAULT_MIN_AREA,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_START,
    DOMAIN,
    EVENT_VISIT,
    EVENT_VISIT_STARTED,
    LOG_SIZE,
    SIGNAL_CAMERA,
    SIGNAL_VISIT,
    STORAGE_VERSION,
    TOPIC_EVENTS,
    TOPIC_TRACKED,
)
from .frigate import FrigateClient

_LOGGER = logging.getLogger(__name__)
RETRY_DELAY = 2
# MQTT records and face names kept in memory
CACHE_SIZE = 100


def _trim(cache: dict) -> None:
    while len(cache) > CACHE_SIZE:
        del cache[next(iter(cache))]


def _iso(timestamp: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(timestamp)).isoformat()


class VisitTracker:
    """State of one camera."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: FrigateClient,
        entrance: dict,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.entrance = entrance
        self.camera: str = entrance[CONF_CAMERA]
        self.client = client
        self.signal = SIGNAL_CAMERA.format(self.camera)
        self.visits: list[dict] = []
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.visits_{self.camera}")
        self._grouper = analysis.VisitGrouper()
        self._records: dict[str, dict] = {}  # last MQTT record per event
        self._faces: dict[str, str] = {}
        self._timer: CALLBACK_TYPE | None = None
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._publish_lock = asyncio.Lock()

    @property
    def in_progress(self) -> bool:
        return self._grouper.visit_id is not None

    @property
    def last_visit(self) -> dict | None:
        """The newest visit that was not rejected."""
        return next((v for v in reversed(self.visits) if "rejected" not in v), None)

    async def async_start(self) -> None:
        stored = await self._store.async_load()
        self.visits = (stored or {}).get("visits", [])
        for topic, handler in (
            (TOPIC_EVENTS, self._on_event),
            (TOPIC_TRACKED, self._on_tracked),
        ):
            self._unsubscribe.append(
                await mqtt.async_subscribe(self.hass, topic, handler)
            )

    @callback
    def async_stop(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        self._cancel_timer()

    @callback
    def _on_event(self, message: mqtt.ReceiveMessage) -> None:
        try:
            payload = json.loads(message.payload)
            after = payload["after"]
            if after["camera"] != self.camera or after["label"] != "person":
                return
            event_id = after["id"]
            ended = payload["type"] == "end"
        except (ValueError, KeyError, TypeError):
            _LOGGER.debug("Ignoring malformed Frigate event message")
            return
        if after.get("false_positive") and not ended:
            return

        self._records[event_id] = after
        _trim(self._records)
        self._collect()  # close an expired visit before adding to it
        if self._grouper.observe(event_id, ended=ended, now=self._now()):
            self.hass.bus.async_fire(
                EVENT_VISIT_STARTED,
                {
                    "camera": self.camera,
                    "visit_id": event_id,
                    "start": _iso(after.get("start_time") or self._now()),
                },
            )
            async_dispatcher_send(self.hass, self.signal)
        self._schedule()

    @callback
    def _on_tracked(self, message: mqtt.ReceiveMessage) -> None:
        """Remember per-frame face names, used only without a sub_label."""
        try:
            payload = json.loads(message.payload)
            if payload.get("type") != "face":
                return
            name = analysis.normalize_name(payload.get("name"))
            if name:
                self._faces[payload["id"]] = name
                _trim(self._faces)
        except (ValueError, KeyError, TypeError, AttributeError):
            _LOGGER.debug("Ignoring malformed tracked object message")

    @staticmethod
    def _now() -> float:
        return dt_util.utcnow().timestamp()

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _schedule(self) -> None:
        self._cancel_timer()
        deadline = self._grouper.deadline()
        if deadline is not None:
            self._timer = async_call_later(
                self.hass, max(0.0, deadline - self._now()), self._on_timer
            )

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self._timer = None
        # The timer may fire a few milliseconds early
        self._collect(slack=0.5)
        self._schedule()

    @callback
    def _collect(self, slack: float = 0.0) -> None:
        finished = self._grouper.collect(self._now() + slack)
        if finished:
            self.entry.async_create_background_task(
                self.hass, self._async_publish(*finished), f"{DOMAIN}_publish"
            )

    async def _async_fetch(self, event_id: str) -> dict | None:
        record = await self.client.async_get_event(event_id)
        if record and record.get("end_time") is None:
            await asyncio.sleep(RETRY_DELAY)
            record = await self.client.async_get_event(event_id) or record
        return record or self._records.get(event_id)

    async def _async_publish(self, visit_id: str, event_ids: list[str]) -> None:
        async with self._publish_lock:  # keep visits in order
            records = await asyncio.gather(*map(self._async_fetch, event_ids))
            events = [
                analysis.parse_event(r, self._faces_for(records)) for r in records if r
            ]
            visit = self._build_visit(visit_id, events)
            self.visits = [*self.visits, visit][-LOG_SIZE:]
            await self._store.async_save({"visits": self.visits})
            if "rejected" not in visit:
                self.hass.bus.async_fire(EVENT_VISIT, visit)
            async_dispatcher_send(self.hass, self.signal)
            async_dispatcher_send(self.hass, SIGNAL_VISIT, visit)

    def _faces_for(self, records: list[dict | None]) -> dict[str, str]:
        """Face fallback applies only when no event of the visit has a name."""
        if any(r and analysis.normalize_name(r.get("sub_label")) for r in records):
            return {}
        return self._faces

    def _build_visit(self, visit_id: str, events: list[analysis.Event]) -> dict:
        options = self.entry.options
        visit = {
            "camera": self.camera,
            "entrance": self.entrance[CONF_NAME],
            "visit_id": visit_id,
        }
        if events:
            start = min(e.start for e in events)
            visit["start"] = _iso(start)
            visit["end"] = _iso(max(e.end for e in events))
        else:
            start = self._now()
            visit["start"] = visit["end"] = _iso(start)

        result = analysis.analyze(
            events,
            options.get(CONF_MIN_AREA, DEFAULT_MIN_AREA) / 100,
            self.entrance[CONF_DIRECTION_MODE],
            self.entrance[CONF_ENTERING_WHEN],
        )
        visit.update(result)
        if "rejected" in result:
            return visit

        hour = dt_util.as_local(dt_util.utc_from_timestamp(start)).hour
        night = analysis.is_night(
            hour,
            options.get(CONF_NIGHT_START, DEFAULT_NIGHT_START),
            options.get(CONF_NIGHT_END, DEFAULT_NIGHT_END),
        )
        visit["night"] = night
        visit["critical_candidate"] = night and not result["names"]
        visit["image_path"] = self._image_path(result["best_event_id"])
        return visit

    def _image_path(self, event_id: str) -> str | None:
        # No query string: the iOS app escapes "?" and gets a 404
        if "frigate" not in self.hass.config.components:
            _LOGGER.warning("Frigate integration not loaded; visit has no image")
            return None
        return f"/api/frigate/notifications/{event_id}/snapshot.jpg"
