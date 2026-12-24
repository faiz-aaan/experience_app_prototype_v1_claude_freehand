"""Puts every request through the search without an AI, and checks the results against what was asked. Free.

    python -m checks.offline
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from guide.config import ROOT
from guide.memory import Memory, norm
from guide.places import LEVEL_PRICE, Places

from .requests import CASES


def broken(rule: str | None, found: list[dict], earlier: set[str], been: set[str]) -> str:
    """What is wrong with a list, or nothing."""
    kind, _, value = (rule or "").partition(":")
    names = [norm(p["name"]) for p in found]
    if len(names) != len(set(names)):
        return "the same place twice"
    if kind == "veg" and any(p["veg"] == "no" for p in found):
        return "non-veg for a vegetarian"
    if kind == "price" and any((p["price_each"] or LEVEL_PRICE.get(p["price_level"]) or 0) > int(value) for p in found):
        return "too expensive"
    if kind == "any" and (not found or not set(value.split(",")) & set(found[0]["cuisines"])):
        return "the first one isn't what they asked for"
    if kind == "none" and any(value in p["cuisines"] for p in found):
        return "food they dislike"
    if kind == "fresh" and set(names) & earlier:
        return "a place they've already seen"
    if kind == "new" and set(names) & been:
        return "a place they've been to"
    return ""


def run() -> list[tuple[str, str, list[str]]]:
    out = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        memory = Memory(Path(folder) / "check.db")
        places = Places(ROOT / "data" / "chennai.json", memory)
        for n, c in enumerate(c for c in CASES if c["find"] is not None):
            person = f"p{n}"
            for fact in c["facts"]:
                memory.remember(person, *fact)
            for name in c["been"]:
                memory.log_visit(person, places.resolve(name), "visited", 5)
            earlier: set[str] = set()
            for turn in range(len(c["says"]) if c["rule"] == "fresh" else 1):
                got = places.find(person, seen=frozenset(earlier), **c["find"])
                found = [places.by_id[p["id"]] for p in got["places"]]
                problem = broken(c["rule"], found, earlier, {norm(b) for b in c["been"]})
                if not found and "hint" not in got:
                    problem = "nothing found, and no way forward"
                earlier |= {norm(p["name"]) for p in found}
                out.append((c["name"] + (f", turn {turn + 1}" if turn else ""), problem, [p["name"] for p in found]))
    return out


if __name__ == "__main__":
    rows = run()
    for name, problem, found in rows:
        print(f"{'PROBLEM: ' + problem if problem else 'ok':<12} {name}: {', '.join(found) or 'nothing, so it offers style cards'}")
    print(f"\n{sum(not r[1] for r in rows)} of {len(rows)} fine")
