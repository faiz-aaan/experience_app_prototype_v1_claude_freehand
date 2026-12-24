"""Is focused luck better than none? Makes a list each way for each persona, with the versions hidden, for a judge to score.

    python -m checks.mixer OUT_FOLDER            our own list of places, free
    python -m checks.mixer OUT_FOLDER --google   real Google results, using the key in .env (about 60 searches)

A: no luck, just the best matches.  B: the mixer.  With --dice, C: luck alone, only the new cuisine.
Writes lists.json (for the judge) and key.json (which list is which).
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

from guide import config
from guide.config import ROOT
from guide.memory import Memory, norm
from guide.places import Places

# Each has something they need, and an open moment when they'd like ideas.
PERSONAS = [
    {"who": "Remote worker, non-veg, prefers continental, not much Indian food. Will travel.",
     "facts": [("like", "continental"), ("dislike", "indian")], "been": ["Kosmo Cafe"],
     "need": ("A cafe to work from, with good food", "cafe", "cafes good for working", {}),
     "open": ("Something different this weekend", "", "interesting restaurants", {})},
    {"who": "Brand new user. Nothing is known about them.", "facts": [], "been": [],
     "need": ("Dinner near T Nagar", "", "dinner restaurants", {"near": "T Nagar"}),
     "open": ("Surprise me", "", "interesting restaurants", {})},
    {"who": "Vegetarian couple in their sixties who love tiffin and calm places. Curious, but not about anything too odd.",
     "facts": [("diet", "vegetarian"), ("like", "south indian")], "been": ["Rayar's Mess", "Murugan Idli Shop"],
     "need": ("Breakfast near Mylapore", "tiffin", "vegetarian breakfast", {"near": "Mylapore"}),
     "open": ("We're a bit bored of the usual", "", "calm vegetarian restaurants", {})},
    {"who": "Student, 250 rupees each at most, loves biryani and spicy food.",
     "facts": [("like", "biryani"), ("budget", "250 each")], "been": ["Sukkubhai Biryani"],
     "need": ("Cheap filling lunch", "biryani", "cheap biryani", {"max_price_each": 250}),
     "open": ("Something new that's still cheap", "", "cheap eats", {"max_price_each": 250})},
    {"who": "Food lover who has tried nearly everything: Korean, Japanese, Thai, Italian.",
     "facts": [("like", "korean"), ("like", "japanese")], "been": ["Aeseo", "Benjarong", "Toscano", "Myeongga Premium Barbeque"],
     "need": ("Seafood dinner", "seafood", "seafood restaurants", {}),
     "open": ("Show me something I haven't had", "", "unusual cuisines", {})},
    {"who": "Family with two small kids. Eats North Indian and pizza. Needs it easy.",
     "facts": [("like", "north indian"), ("like", "pizza")], "been": ["Copper Chimney"],
     "need": ("Family dinner near Anna Nagar", "north indian", "family restaurants", {"near": "Anna Nagar"}),
     "open": ("Not the usual, but the kids have to eat", "", "family friendly restaurants", {})},
]
DAYS = 3


def card(p: dict) -> dict:
    out = {k: p[k] for k in ("name", "area", "cuisines", "known_for", "veg", "price_each", "price_level") if p.get(k)}
    return out | {k: p[k] for k in ("rating", "ratings") if p.get(k)}


def lists(places: Places, person: str, ask, day: int) -> dict[str, list[dict]]:
    _, query, phrase, limits = ask
    rng = random.Random(f"{person}{day}")
    spark = places.sparks(person, rng)[0]
    seen = lambda version: frozenset(norm(n) for n in shown[person, version])  # noqa: E731
    versions = {
        "A": {"query": query, "google_search": phrase, "adventure": "safe"},
        "B": {"query": query, "google_search": phrase, "twist_search": f"{spark} {phrase}", "adventure": "mix"},
        "C": {"query": spark, "google_search": f"{spark} restaurants"},
    }
    if "--dice" not in sys.argv:
        del versions["C"]
    out = {}
    for v, how in versions.items():
        got = places.find(person, seen=seen(v) if day else frozenset(), **how, **limits)
        out[v] = [places.by_id[p["id"]] for p in got["places"]]
        shown[person, v] += [p["name"] for p in out[v]]
    return out


shown: dict = {}


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    key = config.load().google_key if "--google" in sys.argv else None
    judge, answers, numbers = [], [], {v: Counter() for v in "ABC"}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        memory = Memory(Path(tmp) / "check.db")
        places = Places(ROOT / "data" / "chennai.json", memory, key)
        for n, persona in enumerate(PERSONAS):
            for moment in ("need", "open"):
                person = f"{n}{moment}"
                for fact in persona["facts"]:
                    memory.remember(person, *fact)
                for name in persona["been"]:
                    if p := places.resolve(name):
                        memory.log_visit(person, p, "visited", 5)
                for v in "ABC":
                    shown[person, v] = []
                likes = {f[1] for f in persona["facts"] if f[0] == "like"}
                for day in range(DAYS):
                    made = lists(places, person, persona[moment], day)
                    order = random.Random(f"{person}{day}x").sample(sorted(made), len(made))
                    judge.append({"id": len(judge), "person": persona["who"], "been_to": persona["been"], "asked": persona[moment][0],
                                  "time": ["first", "asks for more", "asks for more again"][day],
                                  "lists": {str(i + 1): [card(p) for p in made[v]] for i, v in enumerate(order)}})
                    answers.append({"id": len(answers), "moment": moment, "versions": {str(i + 1): v for i, v in enumerate(order)}})
                    for v, found in made.items():
                        c = numbers[v]
                        c["lists"] += 1
                        c["places"] += len(found)
                        c["short lists"] += len(found) < 4
                        c["kinds of food"] += len({p["cuisines"][0] for p in found if p["cuisines"]})
                        c["new kinds for them"] += sum(not likes & set(p["cuisines"]) for p in found)
    (folder / "lists.json").write_text(json.dumps(judge, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "key.json").write_text(json.dumps(answers, indent=1), encoding="utf-8")
    for v, c in numbers.items():
        if c["lists"]:
            print(v, {k: round(c[k] / c["lists"], 1) for k in c if k != "lists"}, "each, over", c["lists"], "lists")
    if places.google_problem:
        print("Google problem:", places.google_problem)


if __name__ == "__main__":
    main()
