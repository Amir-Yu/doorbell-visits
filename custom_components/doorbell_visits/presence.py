"""Who is at home. Pure logic, no Home Assistant imports.

Evidence per person: the latest door crossing, the phone, and a manual
correction. status() weighs them for a given moment.
"""

from __future__ import annotations

from collections.abc import Sequence

CAMERA_WINS = 10 * 60
PHONE_CONFIRMS = 15 * 60
CONFLICT_AFTER = 30 * 60
# A person leaving opens the door before (or just after) the camera sees them
EXIT_LAG = 10
# Wi-Fi lost while GPS says home counts as away only if the camera saw someone
# unrecognized walk out this close (before or after) to the loss
EXIT_NEAR_WIFI_LOSS = 20 * 60
KEEP_EXITS = 20


def phone_home(person_home: bool, trackers: Sequence[tuple[str | None, str]]) -> bool:
    """Is the phone home, given the person entity and its trackers' (type, state).

    A GPS tracker can keep an old "home" fix for hours (location services off, app
    suspended) and a person is home if any one tracker says so. A router sees the
    phone leave the Wi-Fi, so when every router tracker says away, the phone is away.
    """
    return person_home and not router_only_away(person_home, trackers)


def router_only_away(person_home: bool, trackers: Sequence[tuple[str | None, str]]) -> bool:
    """The person says home but every router tracker lost the phone."""
    routers = [state for kind, state in trackers if kind == "router"]
    routers = [state for state in routers if state in ("home", "not_home")]
    return bool(person_home and routers and "home" not in routers)


def _state(home: bool) -> str:
    return "home" if home else "away"


class Presence:
    """Household presence."""

    def __init__(
        self,
        people: Sequence[str],
        *,
        coverage_complete: bool,
        door_window: float = 60,
        state: dict | None = None,
    ) -> None:
        state = state or {}
        saved = state.get("people", {})
        self._people = {person: dict(saved.get(person, {})) for person in people}
        self._complete = coverage_complete
        self._window = door_window
        self.unknown_inside: int = state.get("unknown_inside", 0)
        self.uncovered_entrance_used: dict | None = state.get("uncovered")
        # Starts of unrecognized people seen leaving: the proof a router-only away needs
        self._exits: list[float] = list(state.get("exits", []))
        # Not saved: door changes are never inferred across a restart
        self._opens: dict[str, float] = {}
        self._pending: list[dict] = []

    def to_dict(self) -> dict:
        return {
            "people": self._people,
            "unknown_inside": self.unknown_inside,
            "uncovered": self.uncovered_entrance_used,
            "exits": self._exits,
        }

    # Evidence

    def phone(
        self, person: str, home: bool | None, now: float, router_only: bool = False
    ) -> None:
        """Record what the phone says. Only home/away flips count as news.

        router_only: away because the router lost it while GPS still says home.
        """
        data = self._people.get(person)
        if data is None or home is None:
            return
        previous = data.get("phone")
        if previous and previous["home"] == home:
            if previous.get("router_only") and not router_only:
                previous["router_only"] = False  # GPS agrees now: no longer in doubt
            return
        # The first reading ever is old news: any door evidence is newer
        data["phone"] = {
            "home": home,
            "time": now if previous else 0,
            "router_only": router_only and not home,
        }
        if previous:
            data.pop("manual", None)

    def manual(self, person: str, home: bool, now: float) -> None:
        if (data := self._people.get(person)) is not None:
            data["manual"] = {"home": home, "time": now}

    def visit(
        self,
        entrance: str,
        has_sensor: bool,
        people: Sequence[tuple[str | None, bool, bool]],
        start: float,
        end: float,
        now: float,
    ) -> None:
        """Apply a finished visit.

        people: (person or None, ends up entering, turned back on the way).
        """
        for person, entering, round_trip in people:
            if round_trip and not person:
                continue  # an unknown person who came back changes no count
            if not person and not entering:
                self._exits = [*self._exits, start][-KEEP_EXITS:]
            crossing = {
                "person": person,
                "entering": entering,
                "entrance": entrance,
                "time": end if entering or round_trip else start,
                "from": start - self._window,
                # The door may open at any point of a round trip
                "until": end + self._window
                if entering
                else (end if round_trip else start) + EXIT_LAG,
            }
            if not has_sensor:
                # Camera alone: recognized people only
                if person:
                    self._apply(crossing, "medium")
                continue
            opened = self._opens.get(entrance)
            if opened is not None and crossing["from"] <= opened <= crossing["until"]:
                self._apply(crossing, "high")
            elif entering and now < crossing["until"]:
                self._pending.append(crossing)

    def door_opened(self, entrance: str, now: float) -> None:
        self._opens[entrance] = now
        waiting = []
        for crossing in self._pending:
            if crossing["entrance"] == entrance and now <= crossing["until"]:
                self._apply(crossing, "high")
            elif now <= crossing["until"]:
                waiting.append(crossing)
        self._pending = waiting

    def _apply(self, crossing: dict, confidence: str) -> None:
        entering = crossing["entering"]
        person = crossing["person"]
        if person is None:
            self.unknown_inside = max(0, self.unknown_inside + (1 if entering else -1))
            return
        data = self._people.get(person)
        if data is None:
            return
        if "door" in data and data["door"]["time"] > crossing["time"]:
            return
        data["door"] = {
            "home": entering,
            "time": crossing["time"],
            "entrance": crossing["entrance"],
            "confidence": confidence,
            "stale": False,
        }
        data.pop("manual", None)

    def uncovered_used(self, entrance: str, now: float) -> None:
        """An entrance without a camera opened: anyone may have used it."""
        self.uncovered_entrance_used = {"entrance": entrance, "time": now}
        for data in self._people.values():
            if "door" in data:
                data["door"]["stale"] = True

    def reset_unknown(self) -> None:
        self.unknown_inside = 0

    # Conclusions

    def _phone(self, phone: dict | None) -> dict | None:
        """The phone's evidence, minus a router-only away nobody walked out to confirm."""
        if not phone or phone["home"] or not phone.get("router_only"):
            return phone
        near = any(abs(t - phone["time"]) <= EXIT_NEAR_WIFI_LOSS for t in self._exits)
        return phone if near else {**phone, "home": True}

    def status(self, person: str, now: float) -> dict:
        data = self._people[person]
        door, manual = (data.get(k) for k in ("door", "manual"))
        phone = self._phone(data.get("phone"))
        conflict = False
        if door and phone and door["home"] != phone["home"]:
            conflict = now - max(door["time"], phone["time"]) > CONFLICT_AFTER

        if manual:
            home, confidence, source, since = manual["home"], "high", "manual", manual["time"]
        elif door and not (door["stale"] and phone) and (
            not phone
            or phone["home"] == door["home"]
            or now - door["time"] <= CAMERA_WINS
            or door["time"] >= phone["time"]
        ):
            home, source, since = door["home"], "door", door["time"]
            confidence = door["confidence"]
            if (
                not home
                and phone
                and not phone["home"]
                and abs(phone["time"] - since) <= PHONE_CONFIRMS
            ) or (not home and self._complete):
                confidence = "high"
            elif not home:
                confidence = "medium"
            if door["stale"]:
                confidence = "low"
        elif phone:
            home, confidence, source, since = phone["home"], "medium", "phone", phone["time"]
        else:
            home, confidence, source, since = None, "low", None, None

        return {
            "state": "unknown" if home is None else _state(home),
            "confidence": confidence,
            "source": source,
            "since": since or None,
            "conflict": conflict,
            "last_crossing": door
            and {
                "entrance": door["entrance"],
                "direction": "in" if door["home"] else "out",
                "time": door["time"],
            },
        }

    def refresh(self, now: float) -> list[dict]:
        """Return the people whose state changed since the last call."""
        changes = []
        for person, data in self._people.items():
            status = self.status(person, now)
            previous = data.get("published")
            if status["state"] == previous:
                continue
            data["published"] = status["state"]
            if previous is None:
                continue
            changes.append(
                {
                    "person": person,
                    "from": previous,
                    "to": status["state"],
                    "confidence": status["confidence"],
                    "source": status["source"],
                    "entrance": data["door"]["entrance"]
                    if status["source"] == "door"
                    else None,
                }
            )
        return changes

    def people_home(self, now: float) -> list[str]:
        return [p for p in self._people if self.status(p, now)["state"] == "home"]

    def house_empty(self, now: float) -> bool:
        statuses = [self.status(p, now) for p in self._people]
        return (
            bool(statuses)
            and self.unknown_inside == 0
            and all(s["state"] == "away" and s["confidence"] != "low" for s in statuses)
        )
