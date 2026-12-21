"""Pure visit logic. No Home Assistant imports."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import dist

DX_THRESHOLD = 0.2
AT_DOOR_X = 0.6
CEILING_Y = 0.45
OVERLAP_SECONDS = 1.0
SAME_SPOT = 0.15  # normalised distance
OPPOSITE = {"arriving": "leaving", "leaving": "arriving"}


@dataclass(frozen=True)
class Event:
    """One Frigate person event."""

    id: str
    start: float
    end: float
    name: str | None
    score: float
    area: float | None
    path: tuple[tuple[float, float, float], ...]  # (timestamp, x, y)
    zones: tuple[str, ...] = ()


def normalize_name(value) -> str | None:
    """Accept "alex", ["alex", 0.93] or nothing."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if not value or str(value).lower() == "unknown":
        return None
    return str(value).capitalize()


def parse_event(raw: Mapping, face_names: Mapping[str, str] | None = None) -> Event:
    """Build an Event from a Frigate record."""
    data = raw.get("data") or {}
    box = data.get("box") or []
    path = data.get("path_data") or raw.get("path_data") or []
    name = normalize_name(raw.get("sub_label"))
    start = float(raw.get("start_time") or 0)
    return Event(
        id=raw["id"],
        start=start,
        end=float(raw.get("end_time") or start),
        name=name or normalize_name((face_names or {}).get(raw["id"])),
        score=float(data.get("top_score") or raw.get("top_score") or 0),
        area=box[2] * box[3] if len(box) == 4 else None,
        path=tuple((float(ts), float(p[0]), float(p[1])) for p, ts in path),
        zones=tuple(raw.get("zones") or raw.get("entered_zones") or ()),
    )


def rejection_reason(event: Event, min_area: float) -> str | None:
    """Why this event is a false detection, or None."""
    if event.path and all(y < CEILING_Y for _, _, y in event.path):
        return "ceiling"
    if event.area is not None and event.area < min_area:
        return "too_small"
    return None


def _legs(xs: list[float]) -> list[str]:
    """Walks of at least DX_THRESHOLD, split where the person turned back."""
    legs: list[str] = []
    low = high = xs[0]
    for x in xs[1:]:
        low, high = min(low, x), max(high, x)
        heading = legs[-1] if legs else None
        if heading != "arriving" and x - low >= DX_THRESHOLD:
            legs.append("arriving")
            high = x
        elif heading != "leaving" and high - x >= DX_THRESHOLD:
            legs.append("leaving")
            low = x
    return legs


def direction(
    events: Iterable[Event], mode: str = "dx", entering_when: str = "dx_positive"
) -> str:
    """Direction of travel.

    "dx": from the first and last path point; the door is on the side people
    move toward when entering. "zones": from the order of outside and inside.
    """
    events = list(events)
    if mode == "zones":
        seen = [
            z
            for event in sorted(events, key=lambda e: e.start)
            for z in event.zones
            if z in ("outside", "inside")
        ]
        if not seen:
            return "unknown"
        if seen[0] == seen[-1]:
            return "passing"
        return "arriving" if seen[-1] == "inside" else "leaving"
    points = sorted(point for event in events for point in event.path)
    if not points:
        return "unknown"
    xs = [x if entering_when == "dx_positive" else 1 - x for _, x, _ in points]
    legs = _legs(xs)
    if legs and legs[0] != legs[-1]:
        return "out_and_back" if legs[0] == "leaving" else "came_and_left"
    dx = xs[-1] - xs[0]
    if dx >= DX_THRESHOLD:
        return "arriving"
    if dx <= -DX_THRESHOLD:
        return "leaving"
    return "at_door" if max(xs) > AT_DOOR_X else "passing"


def _continues(event: Event, group: list[Event]) -> bool:
    """True if the event starts where the group's previous track ended."""
    before = [o for o in group if o.start <= event.start and o.path]
    if not before or not event.path:
        return False
    _, x1, y1 = max(before, key=lambda o: o.end).path[-1]
    _, x2, y2 = event.path[0]
    return dist((x1, y1), (x2, y2)) <= SAME_SPOT


def _can_be_same_person(event: Event, group: list[Event], heading) -> bool:
    if any(
        min(event.end, other.end) - max(event.start, other.start) > OVERLAP_SECONDS
        for other in group
    ):
        return False
    if _continues(event, group):
        return True
    return OPPOSITE.get(heading([event])) != heading(group)


def group_people(
    events: list[Event], heading=direction
) -> list[tuple[str | None, list[Event]]]:
    """Split a visit's events into people.

    Named events group by name. An unnamed event joins the closest group in
    time unless both were on screen together, or it walked the opposite way
    from somewhere else than where that group ended.
    """
    named: dict[str, list[Event]] = {}
    unnamed: list[list[Event]] = []
    ordered = sorted(events, key=lambda e: e.start)
    for event in ordered:
        if event.name:
            named.setdefault(event.name, []).append(event)
    for event in ordered:
        if event.name:
            continue
        candidates = [
            group
            for group in [*named.values(), *unnamed]
            if _can_be_same_person(event, group, heading)
        ]
        if not candidates:
            unnamed.append([event])
            continue
        min(
            candidates,
            key=lambda group: min(
                max(event.start - o.end, o.start - event.end, 0) for o in group
            ),
        ).append(event)
    people = [(name, group) for name, group in named.items()]
    people += [(None, group) for group in unnamed]
    return sorted(people, key=lambda p: min(e.start for e in p[1]))


def analyze(
    events: list[Event],
    min_area: float,
    mode: str = "dx",
    entering_when: str = "dx_positive",
) -> dict:
    """Analyse a finished visit. Returns {"rejected": reason} for false ones."""
    real = [e for e in events if not rejection_reason(e, min_area)]
    if not real:
        reasons = {rejection_reason(e, min_area) for e in events}
        return {"rejected": "+".join(sorted(reasons)) if reasons else "no_events"}
    real.sort(key=lambda e: e.start)

    def heading(group: list[Event]) -> str:
        return direction(group, mode, entering_when)

    people = [
        {
            "name": name,
            "direction": heading(group),
            "event_ids": sorted((e.id for e in group), key=[e.id for e in real].index),
        }
        for name, group in group_people(real, heading)
    ]
    directions = {p["direction"] for p in people}
    names = [p["name"] for p in people if p["name"]]
    named = [e for e in real if e.name]
    return {
        "direction": directions.pop() if len(directions) == 1 else "mixed",
        "names": names,
        "recognized": bool(names),
        "people": people,
        "best_event_id": max(named or real, key=lambda e: e.score).id,
        "event_ids": [e.id for e in real],
    }


def is_night(hour: int, start: int, end: int) -> bool:
    """True if hour is in [start, end), which may wrap past midnight."""
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


class VisitGrouper:
    """Decide which events form a visit and when it is over.

    Call collect() before observe() so an expired visit is closed first.
    """

    def __init__(self, quiet: float = 10.0, max_duration: float = 90.0) -> None:
        self._quiet = quiet
        self._max = max_duration
        self._events: dict[str, bool] = {}  # id -> ended
        self._started = 0.0
        self._last_change = 0.0
        self._reported: set[str] = set()  # capped events that have not ended

    @property
    def visit_id(self) -> str | None:
        return next(iter(self._events), None)

    def observe(self, event_id: str, *, ended: bool, now: float) -> bool:
        """Record an event. True if it started a new visit."""
        if event_id in self._reported:
            if ended:
                self._reported.discard(event_id)
            return False
        known = event_id in self._events
        if ended and not known:
            return False
        started = not self._events
        if started:
            self._started = now
        if not known or ended != self._events[event_id]:
            self._last_change = now
        self._events[event_id] = ended
        return started

    def deadline(self) -> float | None:
        """When the open visit should be collected."""
        if not self._events:
            return None
        cap = self._started + self._max
        if not all(self._events.values()):
            return cap
        return min(cap, self._last_change + self._quiet)

    def collect(self, now: float) -> tuple[str, list[str]] | None:
        """Return (visit_id, event_ids) if the visit is over."""
        deadline = self.deadline()
        if deadline is None or now < deadline:
            return None
        result = self.visit_id, list(self._events)
        self._reported |= {i for i, ended in self._events.items() if not ended}
        self._events = {}
        return result
