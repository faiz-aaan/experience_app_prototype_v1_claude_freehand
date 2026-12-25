"""The "How it thinks" panel: every step behind a reply, and everything the memory holds."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

from ..memory import SINGLE
from ..places import is_veg_diet

_here = Path(__file__).parent
inside = st.components.v2.component(
    "inside", **{k: (_here / f"inside.{k}").read_text(encoding="utf-8") for k in ("css", "js")})

# What the app really does with each thing it remembers. Keep these true to places.py and prompt.py.
USED = {
    "name": "The AI reads it, so it can greet you.",
    "diet": "The AI reads it. It doesn't limit searches.",
    "allergy": "The AI reads it in every chat. Searches can't filter by allergy, so always ask the place too.",
    "like": "Searches balance places close to this with new ones.",
    "dislike": "Searches drop places with this food, or rank them lower.",
    "budget": "The AI reads it, and sets a price limit when it searches.",
    "home_area": "The AI reads it when it decides where to search.",
    "work_area": "The AI reads it when it decides where to search.",
    "about": "The AI reads it to understand you better.",
    "planned": "The AI asks you later how it went.",
    "visited": "Searches leave it out, unless you want to go back.",
    "turned down": "Searches never offer it again.",
    "skipped": "The AI knows you didn't go.",
}


def memory_now(guide, zone: str) -> dict:
    """Everything the memory holds about this person, and how it got there."""
    memory, person = guide.memory, guide.person

    def when(at: str) -> str:
        t, today = datetime.fromisoformat(at).astimezone(ZoneInfo(zone)), datetime.now(ZoneInfo(zone)).date()
        clock = f"{t:%I:%M %p}".lstrip("0")
        return f"Today, {clock}" if t.date() == today else f"{t.day} {t:%b}, {clock}"

    def used(kind: str, value: str) -> str:
        return "Every search drops places without vegetarian food." if kind == "diet" and is_veg_diet(value) else USED.get(kind, "")

    return {
        "facts": [{"id": f["id"], "kind": f["kind"], "value": f["value"], "at": when(f["at"]), "used": used(f["kind"], f["value"]),
                   "single": f["kind"] in SINGLE} for f in memory.facts(person)],
        "places": [{"id": v["id"], "kind": v["status"], "value": v["name"], "at": when(v["at"]), "used": USED.get(v["status"], ""),
                    "rating": v["rating"], "note": v["note"]} for v in memory.visits(person)],
        "suggested": [s["name"] for s in memory.suggestions(person)],
        "talk": [{"who": t["who"], "text": t["text"]} for t in memory.recent_talk(person)],
        "changes": [{**{k: c[k] for k in ("id", "ref", "did", "kind", "value", "was", "by", "why")}, "at": when(c["at"])}
                    for c in memory.changes(person)],
        "chat": {"messages": len(guide.messages), "shown": len(guide._shown)},
        "prompt": memory.summary(person),
        "file": Path(memory.path).name,
    }
