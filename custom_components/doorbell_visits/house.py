"""Feed door sensors, phones and visits into the presence logic."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_HOME, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    TrackStates,
    async_track_state_change_event,
    async_track_state_change_filtered,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import config
from .const import (
    CONF_CAMERA,
    CONF_CONTACT,
    CONF_DOOR_WINDOW,
    CONF_NAME,
    DAILY_RESET_HOUR,
    DEFAULT_DOOR_WINDOW,
    DOMAIN,
    EVENT_PRESENCE,
    EVENT_VISIT,
    SIGNAL_HOUSE,
    STORAGE_VERSION,
)
from .presence import Presence, phone_home, router_only_away

TICK = timedelta(minutes=1)
# direction -> (ends up entering, turned back on the way)
LAST_LEG = {
    "arriving": (True, False),
    "leaving": (False, False),
    "out_and_back": (True, True),
    "came_and_left": (False, True),
}


class House:
    """Presence of the household."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.entrances = config.entrances(entry.options)
        self.names = config.people(hass, entry.options)
        self.people = list(dict.fromkeys(self.names.values()))
        self.coverage = (
            "complete" if all(e[CONF_CAMERA] for e in self.entrances) else "partial"
        )
        self.presence: Presence
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.presence")
        self._day = ""
        self._unsubscribe: list[CALLBACK_TYPE] = []

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self._day = stored.get("day") or self._today()
        self.presence = Presence(
            self.people,
            coverage_complete=self.coverage == "complete",
            door_window=self.entry.options.get(CONF_DOOR_WINDOW, DEFAULT_DOOR_WINDOW),
            state=stored.get("presence"),
        )
        for person in self.people:
            self._read_phone(person)

        contacts = [e[CONF_CONTACT] for e in self.entrances if e[CONF_CONTACT]]
        if contacts:
            self._unsubscribe.append(
                async_track_state_change_event(self.hass, contacts, self._on_contact)
            )
        if self.people:
            self._unsubscribe.append(
                async_track_state_change_event(self.hass, self.people, self._on_person)
            )
            trackers = async_track_state_change_filtered(
                self.hass, TrackStates(False, set(), {"device_tracker"}), self._on_tracker
            )
            self._unsubscribe.append(trackers.async_remove)
        self._unsubscribe.append(
            self.hass.bus.async_listen(EVENT_VISIT, self._on_visit)
        )
        self._unsubscribe.append(
            async_track_time_interval(self.hass, self._on_tick, TICK)
        )
        self.update()

    async def async_stop(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        await self._store.async_save(self._data())

    def status(self, person: str) -> dict:
        status = self.presence.status(person, self.now())
        for item in (status, status["last_crossing"] or {}):
            for key in ("since", "time"):
                if item.get(key):
                    item[key] = dt_util.as_local(
                        dt_util.utc_from_timestamp(item[key])
                    ).isoformat()
        return status

    @staticmethod
    def now() -> float:
        return dt_util.utcnow().timestamp()

    @staticmethod
    def _today() -> str:
        """The day, rolling over at the daily reset hour."""
        return (dt_util.now() - timedelta(hours=DAILY_RESET_HOUR)).date().isoformat()

    def _data(self) -> dict:
        return {"day": self._day, "presence": self.presence.to_dict()}

    @callback
    def update(self) -> None:
        """Publish whatever changed."""
        if (today := self._today()) != self._day:
            self._day = today
            self.presence.reset_unknown()
        for change in self.presence.refresh(self.now()):
            self.hass.bus.async_fire(EVENT_PRESENCE, change)
        self._store.async_delay_save(self._data, 1)
        async_dispatcher_send(self.hass, SIGNAL_HOUSE)

    @callback
    def _read_phone(self, person: str) -> None:
        state = self.hass.states.get(person)
        if state and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            trackers = []
            for entity_id in state.attributes.get("device_trackers") or []:
                tracker = self.hass.states.get(entity_id)
                if tracker:
                    trackers.append(
                        (tracker.attributes.get("source_type"), tracker.state)
                    )
            is_home = state.state == STATE_HOME
            self.presence.phone(
                person,
                phone_home(is_home, trackers),
                self.now(),
                router_only=router_only_away(is_home, trackers),
            )

    @callback
    def _on_tracker(self, event: Event) -> None:
        """A tracker changed: the person may stay home while the router lost them."""
        entity_id = event.data["entity_id"]
        for person in self.people:
            state = self.hass.states.get(person)
            if state and entity_id in (state.attributes.get("device_trackers") or []):
                self._read_phone(person)
        self.update()

    @callback
    def _on_person(self, event: Event) -> None:
        self._read_phone(event.data["entity_id"])
        self.update()

    @callback
    def _on_contact(self, event: Event) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        # Only a real opening; restored or reconnecting sensors do not count
        if not (old and new and old.state == "off" and new.state == "on"):
            return
        for entrance in self.entrances:
            if entrance[CONF_CONTACT] != event.data["entity_id"]:
                continue
            if entrance[CONF_CAMERA]:
                self.presence.door_opened(entrance[CONF_NAME], self.now())
            else:
                self.presence.uncovered_used(entrance[CONF_NAME], self.now())
        self.update()

    @callback
    def _on_visit(self, event: Event) -> None:
        visit = event.data
        entrance = next(
            (e for e in self.entrances if e[CONF_CAMERA] == visit["camera"]), None
        )
        if entrance is None:
            return
        people = []
        for item in visit["people"]:
            if item["direction"] not in LAST_LEG:
                continue
            person = None
            if item["name"]:
                person = self.names.get(item["name"].lower())
                if person is None:
                    continue  # a known face that is not a household member
            entering, round_trip = LAST_LEG[item["direction"]]
            people.append((person, entering, round_trip))

        contact = entrance[CONF_CONTACT] and self.hass.states.get(entrance[CONF_CONTACT])
        self.presence.visit(
            entrance[CONF_NAME],
            bool(contact) and contact.state in ("on", "off"),
            people,
            dt_util.parse_datetime(visit["start"]).timestamp(),
            dt_util.parse_datetime(visit["end"]).timestamp(),
            self.now(),
        )
        self.update()

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self.update()
