"""Focused luck: which places make the list, so it suits them without being the same every time.

A plain random pick would throw away what we know, and a plain ranking gives the same list for ever. So every place
keeps its score, luck nudges it, and some seats are kept for places the ranking alone would never pick.
"""

from __future__ import annotations

import math
import random


# Cuisines that go well with each other: one step away from something they already like.
KIN = {
    "continental": ("italian", "mediterranean", "japanese", "steak"),
    "american": ("mexican", "korean", "barbecue", "italian"),
    "cafe": ("bakery", "mediterranean", "korean", "japanese", "vietnamese"),
    "italian": ("mediterranean", "continental", "mexican", "japanese"),
    "mediterranean": ("lebanese", "italian", "turkish", "goan"),
    "korean": ("japanese", "vietnamese", "mexican", "chinese"),
    "japanese": ("korean", "thai", "continental"),
    "chinese": ("tibetan", "thai", "burmese", "korean"),
    "thai": ("vietnamese", "burmese", "malaysian", "kerala"),
    "mexican": ("korean", "lebanese", "american", "goan"),
    "arabian": ("lebanese", "turkish", "mughlai", "mediterranean"),
    "seafood": ("goan", "kerala", "japanese", "thai"),
    "biryani": ("arabian", "burmese", "kerala", "mughlai"),
    "south indian": ("sri lankan", "kerala", "goan", "burmese"),
    "north indian": ("arabian", "turkish", "tibetan", "goan"),
    "andhra": ("korean", "thai", "mexican", "sri lankan"),
    "dessert": ("japanese", "turkish", "bakery", "korean"),
}
_SAME = {"burger": "american", "burgers": "american", "sandwiches": "american", "steak": "american", "barbecue": "american",
         "pizza": "italian", "pasta": "italian", "european": "continental", "coffee shop": "cafe", "coffee": "cafe", "bakery": "cafe",
         "sushi": "japanese", "ramen": "japanese", "momos": "chinese", "lebanese": "arabian", "turkish": "arabian",
         "shawarma": "arabian", "chettinad": "andhra", "punjabi": "north indian", "mughlai": "north indian",
         "tiffin": "south indian", "dosa": "south indian", "kerala": "seafood", "goan": "seafood", "ice cream": "dessert"}

# How much luck there is, and how many of eight seats go to (little-known, twist) places.
ADVENTURE = {"safe": (0.15, 1, 0), "mix": (0.3, 2, 2), "surprise": (0.8, 3, 3)}


def sparks(there: set[str], likes: set[str], tried: set[str], avoid: set[str], rng: random.Random, n: int = 3) -> list[str]:
    """Cuisines to fuse with their taste: near what they like, not tried yet, drawn by a weighted dice.
    `there` holds the cuisines this city has."""
    weights: dict[str, float] = {}
    for taste, weight in [(t, 3.0) for t in likes] + [(t, 1.5) for t in tried]:
        for step in KIN.get(_SAME.get(taste, taste), ()):
            weights[step] = weights.get(step, 0) + weight
    if not weights:
        weights = {c: 1.0 for c in KIN if c not in ("cafe", "dessert")}
    weights = {c: w for c, w in weights.items() if c in there and c not in tried | likes | avoid}
    return sorted(weights, key=lambda c: -(math.log(weights[c]) + luck(rng)))[:n]


def luck(rng: random.Random) -> float:
    """Gumbel noise. Adding it to scores and sorting is the same as drawing with odds that follow the scores."""
    return -math.log(-math.log(min(max(rng.random(), 1e-9), 1 - 1e-9)))


def little_known(p: dict) -> bool:
    return (p.get("rating") or 0) >= 4.3 and 15 <= (p.get("ratings") or 0) <= 500



def quality(p: dict) -> float:
    """The rating, trusted more when more people gave it. A 5.0 from three people is worth less than a 4.6 from 2,000."""
    if not p.get("rating"):
        return 0.6
    n = p.get("ratings") or 1
    return max(0.0, ((p["rating"] * n + 4.0 * 60) / (n + 60) - 3.5) * 2)


def mix(found: list[dict], limit: int, adventure: str, knows_taste: bool, rng: random.Random) -> list[dict]:
    """Choose the list. Each entry has a place, a score, and whether it's a twist or familiar to them."""
    heat, gems, twists = ADVENTURE[adventure]
    for f in found:
        f["drawn"] = f["score"] + heat * luck(rng)
        f["lane"] = "twist" if f["twist"] else "gem" if little_known(f["place"]) else "main"
    found = sorted(found, key=lambda f: -f["drawn"])
    extra = [f for f in found if f["lane"] == "twist"][twists:]
    found = [f for f in found if f not in extra]
    chosen: list[dict] = []

    def take(rows, n):
        chosen.extend([f for f in rows if f not in chosen][:max(0, n)])

    if knows_taste:  # without this, someone who likes dosa would only ever be shown dosa
        close = [f for f in found if f["familiar"]]
        fresh = [f for f in found if not f["familiar"]]
        n_fresh = min(len(fresh), max(limit // 2, limit - len(close)))
        take([f for f in fresh if f["lane"] == "twist"], min(twists, n_fresh))
        take([f for f in fresh if f["lane"] == "gem"], min(gems, n_fresh - len(chosen)))
        take([f for f in fresh if f["lane"] != "twist"], n_fresh - len(chosen))
        take([f for f in close if f["lane"] == "gem"], min(1, limit - len(chosen)))
        take(close, limit - len(chosen))
    else:
        take([f for f in found if f["lane"] == "twist"], twists)
        take([f for f in found if f["lane"] == "gem"], gems)
    take([f for f in found if f["lane"] != "twist"], limit - len(chosen))
    take(found, limit - len(chosen))
    return sorted(chosen, key=lambda f: -f["score"])
