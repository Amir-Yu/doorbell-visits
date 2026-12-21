"""Notification title and body. Pure logic, no Home Assistant imports."""

from __future__ import annotations

from collections.abc import Mapping

PHRASES = {
    "arriving": ("🏠", "arriving"),
    "leaving": ("🚪", "leaving"),
    "at_door": ("🔔", "at the door"),
    "passing": ("👀", "by the door"),
    "out_and_back": ("🔁", "went out and came back"),
    "came_and_left": ("↩️", "came and left"),
    "unknown": ("👀", "by the door"),
}
EMPTY = {"", "none", "n/a", "-", "nothing", "no one", "nobody"}


def _clean(text: str | None) -> str:
    text = (text or "").strip()
    return "" if text.lower() in EMPTY else text


def _who(people: list[Mapping], ai_who: str) -> str:
    names = [p["name"] for p in people if p["name"]]
    if not names:
        return ai_who[:1].upper() + ai_who[1:] if ai_who else "Someone"
    if len(names) < len(people):
        names.append("someone")
    return " & ".join(names)


def compose(
    visit: Mapping, *, person_visible: bool = True, who: str = "", detail: str = ""
) -> dict:
    """Build the notification for a visit, with the AI's description of the photo."""
    who, detail = _clean(who), _clean(detail)
    people = visit["people"]
    if visit["direction"] == "mixed":
        parts = []
        for direction in dict.fromkeys(p["direction"] for p in people):
            group = [p for p in people if p["direction"] == direction]
            parts.append(f"{_who(group, '')} {PHRASES[direction][1]}")
        title = "↔️ " + ", ".join(parts)
    else:
        icon, phrase = PHRASES[visit["direction"]]
        title = f"{icon} {_who(people, who)} {phrase}"
    body = detail
    if not visit["names"]:
        body = f"{detail} · not recognized" if detail else "not recognized"
    return {
        "title": title,
        "body": body,
        "critical": bool(visit["night"] and not visit["names"] and person_visible),
    }
