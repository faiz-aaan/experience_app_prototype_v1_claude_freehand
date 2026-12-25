"""Finds real food places.

Three sources, merged:
- the starter list in data/, always there;
- OpenStreetMap, downloaded once for the whole city and cached (free, no key);
- Google Places, searched live when a key is set.
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path

import requests

from . import mixer
from .memory import Memory, ago, norm
from .styles import STYLES

log = logging.getLogger(__name__)

OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://maps.vk.com/osm/tools/overpass/api/interpreter")
RETRY_AFTER = (120, 600, 1800)  # seconds
GOOGLE = "https://places.googleapis.com/v1/places:searchText"
LEVEL_PRICE = {"low": 200, "mid": 500, "high": 1500}  # rupees each, used only to rank and filter
GOOGLE_LEVEL = {"PRICE_LEVEL_INEXPENSIVE": "low", "PRICE_LEVEL_MODERATE": "mid",
                "PRICE_LEVEL_EXPENSIVE": "high", "PRICE_LEVEL_VERY_EXPENSIVE": "high"}
VEG_DIETS = ("veg", "jain")
STOP = {"a", "an", "and", "the", "for", "in", "of", "or", "food", "place", "places", "restaurant",
        "restaurants", "good", "best", "some", "something", "with", "near", "me", "eat", "to", "non", "try", "want",
        "different", "new", "any", "other", "more", "options", "cuisine", "cuisines", "style", "spot", "spots", "only",
        "dish", "dishes", "meal", "meals", "dinner", "lunch", "nearby"}
EVERYWHERE = {"anywhere", "everywhere", "whole city", "all over", "any", "city"}
MEANS = {"spicy": ("chettinad", "andhra", "kongu", "korean", "thai")}
# The nearest thing, for when there is too little of what they asked for.
RELATED = {
    "punjabi": ("north indian", "mughlai"),
    "dhaba": ("punjabi", "north indian"), "tandoori": ("north indian", "kebab", "mughlai"), "burger": ("american",),
    "burgers": ("american",), "pasta": ("italian",), "ramen": ("japanese", "korean"), "sushi": ("japanese",),
    "shawarma": ("arabian", "middle eastern"), "lebanese": ("middle eastern", "arabian"), "noodles": ("chinese", "thai", "asian"),
    "momo": ("tibetan",), "steak": ("continental", "barbecue"), "hyderabadi": ("andhra",), "vietnamese": ("thai", "asian"),
}
FEW = 3
NEW_BELOW = 100  # ratings. A place with fewer may be new
OLD_ABOVE = 1500  # with this many, it isn't new, whatever the web says
ENOUGH = 4  # with this many of what they asked for left, no need for a twist
INDIAN = {"south indian", "kerala", "north indian", "punjabi", "mughlai", "chettinad", "andhra", "kongu", "tiffin", "dosa", "udupi",
          "biryani", "chaat", "hyderabadi", "bengali", "gujarati", "rajasthani", "maharashtrian", "north east indian"}
TREATS = {"dessert", "ice cream", "sweets", "confectionery", "pastry", "bakery", "drinks", "snacks", "coffee", "bar"}  # not a meal
# What we ask Google for. Reviews put a search in its dearest group, but so did "serves vegetarian food", which we always used.
FIELDS = ("id,displayName,formattedAddress,location,rating,userRatingCount,priceLevel,primaryTypeDisplayName,"
          "servesVegetarianFood,currentOpeningHours.openNow,currentOpeningHours.weekdayDescriptions,googleMapsUri,"
          "businessStatus").split(",")
RICH = "editorialSummary,photos.name,photos.authorAttributions".split(",")
FEATURES = {"outdoorSeating": "outdoor seating", "goodForGroups": "good for groups", "goodForChildren": "good for children",
            "liveMusic": "live music", "reservable": "takes bookings", "servesCoffee": "coffee", "servesBreakfast": "breakfast",
            "servesDessert": "dessert", "servesBeer": "beer", "servesCocktails": "cocktails", "restroom": "restroom",
            "allowsDogs": "dogs allowed", "delivery": "delivery"}
ON_TOPIC = "contextualContents"  # reviews that fit the search words. Google calls this experimental.
DEEP = ["reviews", "reviewSummary", "generativeSummary", "openingDate", "priceRange", "nationalPhoneNumber", "parkingOptions", *FEATURES]
LANES = {"gem": "hidden gem: rated well by few people", "twist": "twist: fuses their taste with something new"}
GOOGLE_MONTHLY = 6500  # searches, and photos, a month. Google gives 7,000 of each free in India.


def km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def shorten(text: str, size: int = 200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= size else text[:size].rsplit(" ", 1)[0] + "…"


def is_veg_diet(text: str) -> bool:
    text = text.lower()
    if any(w in text for w in ("non veg", "non-veg", "nonveg", "not veg")):
        return False
    return any(w in text for w in VEG_DIETS)


def goes_by(name: str, said: str) -> bool:
    """True if a place goes by what they called it: "dominos" is "Domino's Pizza | T. Nagar". Whole words, from the start of the name."""
    place, wanted = ([w for w in norm(re.sub(r"['’`´]", "", n)).split() if w != "the"] for n in (name, said))
    return bool(wanted) and "".join(wanted) in {"".join(place[:n]) for n in range(1, len(place) + 1)}


def words(text: str) -> list[str]:
    return [w for w in norm(text).split() if w not in STOP and len(w) > 1]


class Places:
    def __init__(self, city_file: Path, memory: Memory, google_key: str | None = None):
        self.city = json.loads(Path(city_file).read_text(encoding="utf-8"))
        self.memory = memory
        self.google_key = google_key
        self.areas = self.city["areas"]
        self.by_id: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.osm_status = "loading"
        self.osm_problems: list[str] = []
        self.google_problem = ""
        self.google_got = Counter()  # how many places came back, and how many had reviews
        self.google_fields = [FIELDS + RICH + DEEP + [ON_TOPIC], FIELDS + RICH + DEEP, FIELDS + RICH, FIELDS]  # a key may refuse some
        self.starter = [self._starter(p) for p in self.city["places"]]
        self.all: list[dict] = []
        self._install(self.starter)

    # Loading
    def _starter(self, p: dict) -> dict:
        return {**p, "key": self.key(p["name"], p["area"]), "at": self.areas[p["area"]], "exact": False,
                "hours": None, "curated": True}

    @staticmethod
    def key(name: str, area: str | None) -> str:
        return f"{norm(name)}|{norm(area or '')}"

    def _install(self, places: list[dict]) -> None:
        with self._lock:
            self.all = places
            for p in places:
                self._register(p)

    def _register(self, p: dict) -> dict:
        """Give a place a short id that stays the same for the life of the app."""
        if "id" not in p:
            p["id"] = f"p{len(self.by_id) + 1}"
            self.by_id[p["id"]] = p
        return p

    def load_osm_in_background(self) -> None:
        def keep_trying():
            for wait in (*RETRY_AFTER, None):
                if self.load_osm() or wait is None:
                    return
                time.sleep(wait)

        threading.Thread(target=keep_trying, daemon=True).start()

    def load_osm(self) -> bool:
        cache_key = "osm:" + self.city["city"]
        data = self.memory.cache_get(cache_key, max_days=30)
        if data is None:
            data = self._download_osm()
            if data:
                self.memory.cache_put(cache_key, data)
        fresh = data is not None
        if not fresh:
            data = self.memory.cache_get(cache_key, max_days=3650)  # an old copy beats none
        if data:
            self._install(self.merge(self.starter, self.parse_osm(json.loads(data))))
        self.osm_status = "ready" if data else "unavailable"
        return fresh

    def _download_osm(self) -> str | None:
        box = ",".join(map(str, self.city["bbox"]))
        query = (f'[out:json][timeout:90];(nwr["amenity"~"^(restaurant|fast_food|cafe|ice_cream|food_court)$"]'
                 f'["name"]({box});nwr["shop"~"^(bakery|confectionery|pastry)$"]["name"]({box}););out center tags;')
        self.osm_problems = []
        for server in OVERPASS:
            try:
                r = requests.post(server, data={"data": query}, timeout=120,
                                  headers={"User-Agent": "city-food-guide/1.0"})
                r.raise_for_status()
                reply = json.loads(r.text)
                if reply.get("elements") and "remark" not in reply:  # a remark means it was cut short
                    return r.text
                self.osm_problems.append(f"{server} sent an incomplete answer: {reply.get('remark', 'no places')}")
            except (requests.RequestException, ValueError) as e:
                self.osm_problems.append(f"{server} failed: {e}")
        log.warning("The wider city map isn't available right now. The app works with its starter list of places "
                    "and will try again by itself.")
        return None

    def nearest_area(self, at) -> str:
        return min(self.areas, key=lambda a: km(self.areas[a], at))

    def parse_osm(self, data: dict) -> list[dict]:
        out = []
        for e in data.get("elements", []):
            t = e.get("tags", {})
            lat = e.get("lat", e.get("center", {}).get("lat"))
            lon = e.get("lon", e.get("center", {}).get("lon"))
            name = t.get("name:en") or t.get("name")
            if not name or lat is None:
                continue
            kind = (t.get("amenity") or t.get("shop", "")).replace("_", " ")
            cuisines = [c.strip().replace("_", " ").lower() for c in t.get("cuisine", "").split(";") if c.strip()]
            if kind in ("cafe", "ice cream", "bakery", "confectionery", "pastry"):
                cuisines.append(kind)
            veg = {"only": "only", "yes": "yes", "no": "no"}.get(t.get("diet:vegetarian"), "unknown")
            if t.get("diet:vegan") == "only":
                veg = "only"
            area = self.nearest_area((lat, lon))
            out.append({
                "key": self.key(name, area), "name": name, "area": area, "at": [lat, lon], "exact": True,
                "cuisines": cuisines, "known_for": "", "veg": veg, "price_level": None, "price_each": None,
                "address": ", ".join(filter(None, [t.get("addr:housenumber"), t.get("addr:street")])),
                "hours": t.get("opening_hours"), "source": "OpenStreetMap", "curated": False,
            })
        return out

    @staticmethod
    def merge(starter: list[dict], extra: list[dict]) -> list[dict]:
        """Keep one entry per place: a starter place takes its exact spot and hours from the map."""
        out = list(starter)
        named: dict[str, list[dict]] = {}
        for s in starter:
            named.setdefault(norm(s["name"]), []).append(s)
        for e in extra:
            twin = next((s for s in named.get(norm(e["name"]), []) if km(s["at"], e["at"]) < 2), None)
            if twin is None:
                out.append(e)
            elif not twin["exact"]:
                twin.update(at=e["at"], exact=True, hours=e["hours"])
                if twin["veg"] == "unknown":
                    twin["veg"] = e["veg"]
        return out

    # Where things are
    def locate(self, text: str | None, here=None) -> tuple[list[float] | None, str | None]:
        """Turn "me", an area, a known place or a place id into a point. Returns (point, label)."""
        if p := self.by_id.get(text or ""):
            return p["at"], p["name"]
        wanted = norm(text or "")
        if wanted in EVERYWHERE or wanted == norm(self.city["city"]):
            return None, None
        if wanted in ("", "me", "here", "my location", "nearby"):
            return (list(here), "where they are") if here else (None, None)
        names = {norm(a): a for a in self.areas}
        names.update({norm(k): v for k, v in self.city.get("aliases", {}).items()})
        if wanted in names:
            area = names[wanted]
            return self.areas[area], area
        inside = [n for n in names if f" {n} " in f" {wanted} " or f" {wanted} " in f" {n} "]
        if inside:
            area = names[max(inside, key=len)]
            return self.areas[area], area
        for p in self.all:
            if norm(p["name"]) == wanted:
                return p["at"], p["name"]
        return None, None

    # Google
    def _phrase(self, search: str, veg: bool, area: str = "") -> str:
        """The exact words Google is asked."""
        city = self.city["city"]
        search = " ".join(re.sub(rf"\b(?:all over|across|in|around)?\s*{re.escape(city)}\b", " ", search, flags=re.I).split()).strip(" ,")
        if veg and "veg" not in norm(search):
            search = f"vegetarian {search}"
        return f"{search} in {area + ', ' if area else ''}{city}"

    def google(self, search: str, at, max_km: float, veg: bool, area: str = "", newly_opened: bool = False) -> list[dict]:
        body = {
            "textQuery": self._phrase(search, veg, area),
            "pageSize": 20,
            "locationBias": {"circle": {"center": {"latitude": at[0], "longitude": at[1]},
                                        "radius": min(max_km, 50) * 1000.0}},
            **({"includeFutureOpeningBusinesses": True} if newly_opened else {}),
        }
        tiers = self.google_fields  # searches run side by side, so each keeps its own place in the list
        while True:
            fields = tiers[0]
            r = requests.post(GOOGLE, json=body, timeout=8, headers={
                "X-Goog-Api-Key": self.google_key, "X-Goog-FieldMask": ",".join(f if f == ON_TOPIC else "places." + f for f in fields)})
            if r.status_code not in (400, 403) or len(tiers) == 1:
                break
            tiers = tiers[1:]
            self.google_fields = min(self.google_fields, tiers, key=len)  # ask for less from now on
        self.google_problem = "" if r.ok else f"Google answered {r.status_code}: {r.text[:300]}"
        r.raise_for_status()
        out = []
        reply = r.json()
        for g, on_topic in zip_longest(reply.get("places", []), reply.get(ON_TOPIC, [])[: len(reply.get("places", []))], fillvalue={}):
            status = g.get("businessStatus", "OPERATIONAL")
            if status != "OPERATIONAL" and not (newly_opened and status == "FUTURE_OPENING"):
                continue
            where = [g["location"]["latitude"], g["location"]["longitude"]]
            area, name = self.nearest_area(where), g["displayName"]["text"]
            hours = g.get("currentOpeningHours", {})
            kind = g.get("primaryTypeDisplayName", {}).get("text", "").lower().replace(" restaurant", "")
            veg_ok = {True: "yes", False: "no"}.get(g.get("servesVegetarianFood"), "unknown")
            fresh = {
                "key": self.key(name, area), "name": name, "area": area, "at": where, "exact": True,
                "cuisines": [kind] if kind else [], "known_for": g.get("editorialSummary", {}).get("text", ""),
                "veg": "only" if kind in ("vegetarian", "vegan") else veg_ok,
                "price_level": GOOGLE_LEVEL.get(g.get("priceLevel")), "price_each": None,
                "address": g.get("formattedAddress", ""),
                "hours": "; ".join(hours.get("weekdayDescriptions", [])) or None, "open_now": hours.get("openNow"),
                "rating": g.get("rating"), "ratings": g.get("userRatingCount"), "url": g.get("googleMapsUri"),
                "photo": next(iter(g.get("photos", [])), None), "source": "Google", "curated": False,
                **self._deeper(g, on_topic),
            }
            self.google_got.update(places=1, reviews=bool(fresh["reviews"] or fresh["on_topic"]), summaries=bool(fresh["summary"]))
            with self._lock:
                old = next((p for p in self.by_id.values() if p["key"] == fresh["key"]), None)
                if old:
                    old.update({k: v for k, v in fresh.items()
                                if v not in (None, "", []) and not (old["curated"] and k in ("cuisines", "known_for", "curated", "source"))})
                    out.append(old)
                else:
                    out.append(self._register(fresh))
        return out

    @staticmethod
    def _deeper(g: dict, on_topic: dict) -> dict:
        """What people say about a place, and what it has."""
        def read(rows):
            return [{"text": x["text"]["text"], "rating": x.get("rating"), "when": x.get("relativePublishTimeDescription", ""),
                     "at": x.get("publishTime", ""), "by": x.get("authorAttribution", {}).get("displayName", "")}
                    for x in rows if x.get("text", {}).get("text")]

        reviews = read(g.get("reviews", []))
        quotes = [j["reviewJustification"]["highlightedText"]["text"] for j in on_topic.get("justifications", [])
                  if j.get("reviewJustification", {}).get("highlightedText", {}).get("text")]
        summary = g.get("reviewSummary", {}).get("text") or g.get("generativeSummary", {}).get("overview") or {}
        low, high = (g.get("priceRange", {}).get(k, {}).get("units") for k in ("startPrice", "endPrice"))
        has = {label: g[field] for field, label in FEATURES.items() if field in g}
        if parking := g.get("parkingOptions"):
            has["parking"] = any(parking.values())
        opens = g.get("openingDate") or {}
        recent = (datetime.now(timezone.utc) - timedelta(days=270)).isoformat()
        looks_new = 0 < g.get("userRatingCount", 0) <= 80 and bool(reviews) and all(x["at"] > recent for x in reviews)
        return {"reviews": reviews, "on_topic": read(on_topic.get("reviews", [])), "quote": next(iter(quotes), ""),
                "summary": summary.get("text", ""), "phone": g.get("nationalPhoneNumber"), "has": has or None,
                "price_range": [int(low), int(high) if high else None] if low else None,
                "newness": "not open yet" + (f", opens {opens.get('month', '?')}/{opens['year']}" if opens.get("year") else "")
                if g.get("businessStatus") == "FUTURE_OPENING" else "looks new: few reviews, all recent" if looks_new else ""}

    def check(self, place: dict, question: str) -> dict:
        """Everything known about one place that could answer a question, whatever the question is."""
        about = []
        if self.google_key and self.memory.count_use("google search", GOOGLE_MONTHLY):
            try:  # Asking with their words brings back the reviews that mention them.
                near = [g for g in self.google(f"{place['name']} {question}", place["at"], 3, False, place["area"])
                        if self._same(g, place)]
                if near:
                    about = near[0].get("on_topic") or []
                    if near[0] is not place:
                        place.update({k: v for k, v in near[0].items() if v not in (None, "", []) and k not in
                                      ("id", "key", "name", "area", "cuisines", "known_for", "veg", "source", "curated")})
            except requests.RequestException as e:
                log.warning("Google Places search failed: %s", type(e).__name__)
        out = self.describe(place, None, {}, {}, None)
        out.update({k: v for k, v in (("phone", place.get("phone")), ("google_summary", shorten(place.get("summary"), 600))) if v})
        if has := place.get("has"):
            out["has"] = [k for k, v in has.items() if v]
            out["does_not_have"] = [k for k, v in has.items() if not v]
        reviews = list({x["text"]: x for x in about + (place.get("reviews") or [])}.values())
        out["reviews"] = [self._quote(x, 700) for x in reviews[:8]] or "none available"
        return out

    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        one, two = norm(a["name"]), norm(b["name"])
        return km(a["at"], b["at"]) < 3 and (one == two or f" {two} " in f" {one} " or f" {one} " in f" {two} ")

    def _on_topic(self, p: dict) -> str:
        """The line from a review that best fits what was searched for."""
        return shorten(p.get("quote")) or next((self._quote(x) for x in p.get("on_topic") or []), "")

    @staticmethod
    def _quote(x: dict, size: int = 200) -> str:
        return f"{shorten(x['text'], size)} ({x['rating']} stars, {x['when']})"

    def add_photos(self, places: list[dict]) -> None:
        """Turn Google's photo names into addresses the page can load. The key stays on this side."""
        def load(p):
            if not self.memory.count_use("google photo", GOOGLE_MONTHLY):
                return
            try:
                r = requests.get(f"https://places.googleapis.com/v1/{p['photo']['name']}/media", timeout=5,
                                 headers={"X-Goog-Api-Key": self.google_key},
                                 params={"maxWidthPx": 640, "skipHttpRedirect": "true"})
                r.raise_for_status()
                credit = next(iter(p["photo"].get("authorAttributions", [])), {})
                p["image"], p["photo_by"] = r.json()["photoUri"], credit.get("displayName", "")
            except (requests.RequestException, ValueError, KeyError) as e:
                log.warning("A photo didn't load: %s", type(e).__name__)

        wanted = [p for p in places if p.get("photo") and not p.get("image")]
        if wanted and self.google_key:
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(load, wanted))

    # Searching
    def _taste(self, person: str, vegetarian: bool, non_vegetarian: bool) -> dict:
        """What this person's memory rules in and out."""
        facts = self.memory.facts(person)
        visits = self.memory.visits(person)
        been = [v for v in visits if v["status"] == "visited"]
        no = [v for v in visits if v["status"] == "turned down"]
        likes = {w for f in facts if f["kind"] == "like" for w in (norm(f["value"]), *words(f["value"]))}
        avoid = set()
        for f in facts:
            if f["kind"] == "dislike":  # "not much Indian food, prefers continental" says two things
                against, _, instead = re.sub(r"\b(prefers?|but likes?|but loves?|rather)\b", "|", norm(f["value"])).partition("|")
                avoid |= set(words(against))
                likes |= set(words(instead))
        return {
            "veg": vegetarian or any(is_veg_diet(f["value"]) for f in facts if f["kind"] == "diet"),
            "non_veg": non_vegetarian,
            "dislikes": {norm(f["value"]) for f in facts if f["kind"] == "dislike"},
            "avoid": avoid,
            "likes": likes,
            "tried": {c for v in been for c in v["cuisines"].split(",") if c},
            "been": {v["place_key"]: v for v in been},
            "been_names": {norm(v["name"]) for v in been},  # another branch of the same place isn't new
            "no": {v["place_key"] for v in no},
        }

    @staticmethod
    def _avoids(p: dict, avoid: set[str], wanted: list[str]) -> bool:
        """True for food they aren't keen on, unless it's what they just asked for."""
        kinds = {w for c in p["cuisines"] if c not in wanted for w in (c, *c.split())}
        if INDIAN & kinds:
            kinds.add("indian")
        return bool(kinds & avoid) and not (avoid & set(wanted))

    def sparks(self, person: str, rng: random.Random | None = None) -> list[str]:
        """Cuisines worth fusing with their taste today."""
        taste = self._taste(person, False, False)
        there = Counter(c for p in self.all for c in p["cuisines"])
        return mixer.sparks({c for c, n in there.items() if n >= 2}, taste["likes"], taste["tried"], taste["avoid"], rng or random.Random(f"{person}{time.time() // 600}"))

    @classmethod
    def _allowed(cls, p: dict, taste: dict, max_price: float | None = None) -> bool:
        return not cls._ruled_out(p, taste, max_price)

    @staticmethod
    def _ruled_out(p: dict, taste: dict, max_price: float | None = None) -> str:
        """Why this place can't be offered, or nothing if it can."""
        if taste["veg"] and p["veg"] == "no":
            return "No vegetarian food"
        if taste["non_veg"] and p["veg"] == "only":
            return "Only vegetarian food"
        price = p["price_each"] or (p.get("price_range") or [None])[0] or LEVEL_PRICE.get(
            p["price_level"] or ("high" if "fine dining" in p["cuisines"] else None))
        if max_price and price and price > max_price:
            return "Over the budget"
        if p["key"] in taste["no"]:
            return "You said no to it before"
        return "A food you dislike" if any(norm(c) in taste["dislikes"] for c in p["cuisines"]) else ""

    def find(self, person: str, query: str = "", google_search: str = "", near: str | None = None, here=None, max_km: float | None = None,
             vegetarian: bool = False, non_vegetarian: bool = False, max_price_each: float | None = None,
             include_visited: bool = False, limit: int = 8, twist_search: str = "", adventure: str = "mix",
             newly_opened: bool = False, names: list[str] | None = None,
             seen: frozenset[str] = frozenset(), said_no: frozenset[str] = frozenset(), tell=lambda **info: None) -> dict:
        """`names` looks up exactly those places. `seen` holds the names of places to leave out because they've been on the screen already.
        `said_no` holds places and chains they turned down in this conversation, in their words.
        `tell` is told how the search goes, for the panel that shows it. Nothing here depends on it."""
        if any(w in ("veg", "vegetarian") for w in norm(query).split()):
            vegetarian, non_vegetarian = vegetarian or is_veg_diet(query), non_vegetarian or not is_veg_diet(query)
        taste = self._taste(person, vegetarian, non_vegetarian)
        veg, been = taste["veg"], taste["been"]
        suggested = self.memory.recently_suggested(person)

        at, label = self.locate(near, here)
        unknown_area = bool(near) and at is None and norm(near) not in EVERYWHERE | {norm(self.city["city"])}
        origin = at or self.city["center"]
        reach = 60 if names else max_km or (6 if at else 40)

        # Two searches at once: what they asked for, and that fused with something new. In tests, a twist helped when they
        # were open to ideas, and got in the way when they had asked for one kind of food, unless that was running out.
        specific = bool(words(query)) and adventure != "surprise"
        if adventure == "safe" or (specific and not seen):
            twist_search = ""
        names = [n.strip() for n in names or [] if n.strip()][:6]
        search = google_search.strip() or f"{query} restaurants".strip()
        area = label if label in self.areas else ""
        jobs = [q for q in (names or (search, twist_search.strip()))
                if q and self.google_key and self.memory.count_use("google search", GOOGLE_MONTHLY)]

        tell(memory_used=self._memory_used(person, taste, suggested))
        filters = [("Food", ", ".join(names) or query or "anything"), ("Where", f"{label}, within {reach:g} km" if at else f"All of {self.city['city']}"),
                   ("Budget", f"Up to ₹{max_price_each:g} each" if max_price_each else ""),
                   ("Diet", "Vegetarian" if veg else "Non-veg" if non_vegetarian else ""), ("New places", "Only" if newly_opened else ""),
                   ("Variety", {"safe": "Just what was asked", "surprise": "Something different"}.get(adventure, "A mix of close and new")),
                   ("Already shown", "Skipped" if seen and not names else ""), ("Places you've been to", "Allowed" if include_visited else "Skipped")]
        asks = [{"phrase": self._phrase(q, veg, area), "why": "looks up a name" if names else "adds a twist" if i else "what was asked",
                 "state": "live"} for i, q in enumerate(jobs)]
        tell(filters=[f for f in filters if f[1]], google=asks, google_on=bool(self.google_key), own=0 if names else len(self.all))

        def ask_google(q, ask):
            began, got = time.monotonic(), []
            try:
                got = self.google(q, origin, reach, veg, area, newly_opened)
                ask.update(state="done", found=len(got))
            except requests.RequestException as e:
                log.warning("Google Places search failed: %s", type(e).__name__)
                ask.update(state="failed")
            ask["seconds"] = round(time.monotonic() - began, 1)
            tell(google=asks)
            return got

        with ThreadPoolExecutor(6) as threads:
            replies = list(threads.map(ask_google, jobs, asks))
        if names:
            replies = [self._named(names, sum(replies, []) + self.all, newly_opened)]
        asked, twist = (replies + [[], []])[:2]
        rank = {p["key"]: i for i, p in enumerate(asked)}
        on_google = {p["key"] for p in asked + twist}
        twists = {p["key"] for p in twist} - set(rank)
        found = list({p["key"]: p for p in asked + twist}.values())
        ids = {id(p) for p in found}
        pool = found + [p for p in self.all if id(p) not in ids and not names]
        everything, out = len(pool), Counter()  # out: why places were dropped, and how many
        if newly_opened:  # an old favourite is no answer to "what's new?"
            pool = [p for p in pool if self.newness(p)]
            out["Not known to be new"] = everything - len(pool)
        wanted = self._wanted(query, pool)
        # Our own list can offer a twist too: a place with the new cuisine named in the phrase.
        kinds = {c for p in pool for c in p["cuisines"]}
        fused = {w for w in self._wanted(twist_search, pool) if w in kinds and w not in wanted and w != "cafe"}


        rng = random.Random(f"{person}{date.today()}{query}{len(seen)}")
        hidden, shown_before, scored = [], 0, []
        for p in pool:
            if why := self._ruled_out(p, taste, max_price_each):
                out[why] += 1
                continue
            if any(goes_by(p["name"], n) for n in said_no):
                out["You said no to it"] += 1
                continue
            match, direct = self._match(p, wanted)
            if p["key"] in rank or p["key"] in twists:
                # Google searches menus and reviews too, so trust it even if the name doesn't say so.
                match, direct = max(match, 1 if p["key"] in rank else 0.9), True
            is_twist = p["key"] in twists or (not match and bool(fused & set(p["cuisines"])))
            if is_twist and p["key"] not in twists:
                match, direct = 0.9, True
            if wanted and not match or is_twist and veg and p["veg"] == "unknown":
                out["A different kind of food"] += 1
                continue
            distance = km(origin, p["at"])
            if not include_visited and (p["key"] in been or norm(p["name"]) in taste["been_names"]):
                if distance <= reach:
                    hidden.append(p["name"])
                out["You've been there"] += 1
                continue
            if norm(p["name"]) in seen and not names:  # another branch of the same place isn't new either
                shown_before += 1
                out["Already shown in this chat"] += 1
                continue
            over = max_price_each and ((p.get("price_range") or [0, 0])[1] or 0) > max_price_each
            parts = {  # every reason for a place's rank, in points. The panel shows these same numbers.
                "Right kind of food": match * 3,
                "Only similar to what was asked": 0 if direct else -4,
                "High in Google's results": 1.5 * (1 - rank[p["key"]] / 20) if p["key"] in rank else 0,
                "Opened lately": 3 if newly_opened and p.get("newness") else 0,  # a better sign than having few ratings
                "On the hand-picked list": 1 if p["curated"] else 0,
                "Rating": mixer.quality(p),
                "Type of food is known": 0.5 if p["cuisines"] else -1,
                "Distance": -distance / (4 if at else 40),
                "Suggested lately": -2.5 if p["key"] in suggested else 0,
                "A food you're not keen on": -3 if self._avoids(p, taste["avoid"], wanted) else 0,
                "Sweets or drinks, not a meal": -1.5 if not wanted and p["cuisines"] and set(p["cuisines"]) <= TREATS else 0,
                "Price unknown": -2.5 if max_price_each and not (p["price_each"] or p["price_level"] or p.get("price_range")) else 0,
                "Only partly in budget": -1.5 if over else 0,
                "You've been and want to go back": 3 if include_visited and p["key"] in been else 0,
            }
            score = sum(parts.values())
            familiar = any(c in taste["tried"] or c in taste["likes"] or set(words(c)) & taste["likes"] for c in p["cuisines"])
            scored.append({"score": score, "familiar": familiar, "distance": distance, "place": p, "direct": direct,
                           "twist": is_twist, "parts": parts})
        fit = len(scored)
        if sum(s["direct"] for s in scored) >= FEW:
            scored = [s for s in scored if s["direct"]]
            out["Only similar, not the real thing"] = fit - len(scored)
        inside = [s for s in scored if s["distance"] <= reach]
        # Better to offer something further away, and say so, than next to nothing.
        widened = len(inside) < FEW and len(scored) > len(inside)
        if not widened:
            out["Too far away"] = len(scored) - len(inside)
            scored = inside
        if veg:
            sure = {id(p) for p in self._sure([s["place"] for s in scored])}
            out["Vegetarian food not confirmed"] = len(scored) - len(sure)
            scored = [s for s in scored if id(s["place"]) in sure]

        best: dict[str, dict] = {}  # one branch of each place is enough
        for s in sorted(scored, key=lambda s: -s["score"]):
            best.setdefault(norm(s["place"]["name"]), s)
        out["Another branch of the same place"] = len(scored) - len(best)
        scored = list(best.values())

        knows_taste = bool(taste["tried"] or taste["likes"])
        if specific and sum(not s["twist"] for s in scored) >= ENOUGH:
            out["An extra idea that wasn't needed"] = sum(s["twist"] for s in scored)
            scored = [s for s in scored if not s["twist"]]
        chosen = mixer.mix(scored, limit, adventure, knows_taste, rng)
        out["Ranked lower"] = len(scored) - len(chosen)
        tell(checked=everything, dropped=[(why, n) for why, n in out.items() if n], kept=len(chosen), widened=widened, picks=[
            {"name": s["place"]["name"], "area": s["place"]["area"], "points": round(s["score"], 2), "luck": round(s["drawn"] - s["score"], 2),
             "lane": {"gem": "Hidden gem", "twist": "A twist"}.get(s["lane"], ""), "km": round(s["distance"], 1) if at else None,
             "rating": s["place"].get("rating"), "ratings": s["place"].get("ratings"),
             "parts": [(k, round(v, 2)) for k, v in s["parts"].items() if round(v, 2)]} for s in chosen])
        direct = sum(s["direct"] for s in scored)
        few = direct < FEW
        return {
            "searched_around": label or f"all of {self.city['city']}",
            **({"area_not_recognised": near} if unknown_area else {}),
            **({"widened": f"Only {len(inside)} within {reach:g} km, so this covers the whole city. Say it's further."} if widened else {}),
            "distance_is": ("straight line from where they are" if label == "where they are" else f"straight line from {label}. You don't know "
                            "how far it is from the person") if at else "not given, because no starting point is known",
            "places": [{**self.describe(s["place"], s["distance"] if at else None, been, suggested,
                                        ("close to their taste" if s["familiar"] else "new for them") if knows_taste else None,
                                        price_cap=max_price_each),
                        **({"newness": self.newness(s["place"])} if newly_opened else {}),
                        **({"lane": LANES[s["lane"]]} if s["lane"] in LANES else {}),
                        **({"reviewers_say": say} if (say := self._on_topic(s["place"])) and s["place"]["key"] in on_google else {}),
                        **({"google_summary": shorten(s["place"]["summary"], 220)} if s["place"].get("summary") else {})}
                       for s in chosen],
            **({"left_out_because_shown_before": shown_before} if shown_before else {}),
            **({"not_found": missing} if (missing := [n for n in names if not any(self._called(n, s["place"]) for s in chosen)]) else {}),
            "total_matches": len(scored),
            **({"only_similar": f"{len(scored) - direct} of these aren't really that, just the nearest thing."} if direct < len(scored) else {}),
            "left_out_because_visited": hidden[:10],
            **({"hint": f"{'Little' if direct else 'Nothing'} fits. Be honest about that in a few words, then use "
                        "offer_styles so they can pick a direction."} if few and not newly_opened and not names else {}),
            **({"hint": "Nothing here is known to be new. Go by the web notes, or say you couldn't find out."} if newly_opened and not chosen else {}),
        }

    @staticmethod
    def _sure(pool: list[dict]) -> list[dict]:
        """For a vegetarian. A diet is a rule and not a matter of points, so this leaves out places where vegetarian food isn't
        confirmed. They're only for when there is too little else, and then the AI is told that it's not known."""
        sure = [p for p in pool if p["veg"] != "unknown"]
        return sure if len({norm(p["name"]) for p in sure}) >= ENOUGH else pool

    def _memory_used(self, person: str, taste: dict, suggested: dict) -> list[tuple[str, str]]:
        """What the memory changes in a search: what it holds, and what that does."""
        facts = self.memory.facts(person)
        said = {k: ", ".join(f["value"] for f in facts if f["kind"] == k) for k in ("diet", "like", "dislike")}
        return [(what, does) for what, does in (
            (f"Diet: {said['diet']}", "Drops places without vegetarian food, or where it isn't confirmed" if taste["veg"] else "Doesn't limit this search") if said["diet"] else ("", ""),
            (f"Likes: {said['like']}" if said["like"] else "", "Balances places close to your taste with new ones"),
            (f"Dislikes: {said['dislike']}" if said["dislike"] else "", "Drops or ranks down places with that food"),
            (f"Places you've been to: {len(taste['been'])}" if taste["been"] else "", "Leaves them out, unless you want to go back"),
            (f"Places you turned down: {len(taste['no'])}" if taste["no"] else "", "Never offers them again"),
            (f"Suggested in the last 21 days: {len(suggested)}" if suggested else "", "Ranks them 2.5 points lower")) if what]

    @staticmethod
    def newness(p: dict) -> str:
        if p.get("newness"):
            return p["newness"]
        if p.get("reviews"):  # they would have shown it
            return ""
        return f"may be new: only {p['ratings']} ratings" if 0 < (p.get("ratings") or 0) <= NEW_BELOW else ""

    @staticmethod
    def _called(name: str, p: dict) -> bool:
        one, two = (norm(unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode()) for n in (name, p["name"]))
        return bool(one and two) and (f" {two} " in f" {one} " or f" {one} " in f" {two} ")

    def _named(self, names: list[str], pool: list[dict], new: bool) -> list[dict]:
        """The best match for each name. `new` means the web said these opened lately."""
        out = []
        for name in names:
            p = next((p for p in pool if self._called(name, p)), None)
            if p is None or p in out:
                continue
            if new and not p.get("newness") and (p.get("ratings") or 0) <= OLD_ABOVE:
                p["newness"] = "opened lately, says the web"
            out.append(p)
        return out

    def styles(self, person: str, near: str | None = None, here=None, max_km: float | None = None,
               vegetarian: bool = False, non_vegetarian: bool = False, limit: int = 9) -> list[dict]:
        """Kinds of food that have enough places for this person to choose from, the least tried first."""
        taste = self._taste(person, vegetarian, non_vegetarian)
        at, _ = self.locate(near, here)
        pool = [p for p in self.all if self._allowed(p, taste) and p["key"] not in taste["been"]
                and (not (at and max_km) or km(at, p["at"]) <= max_km)]
        out = []
        for s in STYLES:
            fits = [p for p in pool if any(c in s.cuisines for c in p["cuisines"])]
            count = len({norm(p["name"]) for p in (self._sure(fits) if taste["veg"] else fits)})
            if count >= FEW:
                known = any(c in taste["tried"] or set(words(c)) & taste["likes"] for c in s.cuisines)
                out.append({"label": s.label, "art": s.art, "count": count, "known": known})
        if len(out) > limit:  # keep a couple of familiar ones, and vary the rest from day to day
            random.Random(f"{person}{date.today()}").shuffle(out)
            known = [s for s in out if s["known"]][:2]
            out = (known + [s for s in out if s not in known])[:limit]
        return out

    @staticmethod
    def _wanted(query: str, pool: list[dict]) -> list[str]:
        """Split a request into words, keeping cuisines such as "north indian" whole."""
        text = f" {norm(query)} "
        for s in STYLES:  # picked from the style cards
            if f" {norm(s.label)} " in text:
                text = text.replace(f" {norm(s.label)} ", f" |{'|'.join(s.cuisines)}| ")
        phrases = [w for w in text.split("|")[1:-1] if w.strip()]
        text = " ".join(t for i, t in enumerate(text.split("|")) if t.strip() not in phrases)
        for c in sorted({c for p in pool for c in p["cuisines"] if " " in c}, key=len, reverse=True):
            if f" {c} " in f" {text} ":
                phrases.append(c)
                text = f" {text} ".replace(f" {c} ", " ")
        return phrases + [w for w in words(text) if w not in ("veg", "vegetarian", "pure", "nonveg")]

    @staticmethod
    def _match(p: dict, wanted: list[str]) -> tuple[float, bool]:
        """How well a place fits the words, and whether it really is that or only the nearest thing."""
        if not wanted:
            return 0, True
        strong = set(words(" ".join([p["name"], *p["cuisines"]])))
        weak = set(words(p["known_for"]))

        def hit(w, bag):
            return any(w == b or (len(w) > 3 and (b.startswith(w) or (len(b) > 3 and w.startswith(b)))) for b in bag)

        def worth(w):
            if w in p["cuisines"] or (" " not in w and hit(w, strong)):
                return 1
            if any(c in p["cuisines"] for c in MEANS.get(w, ())) or (" " not in w and hit(w, weak)):
                return 0.8
            return 0

        found = sum(map(worth, wanted))
        if not found:
            return 0.4 if any(c in p["cuisines"] for w in wanted for c in RELATED.get(w, ())) else 0, False
        return found / len(wanted) ** 0.5, True

    @staticmethod
    def describe(p: dict, distance, been: dict, suggested: dict, taste: str | None, price_cap=None) -> dict:
        d = {"id": p["id"], "name": p["name"], "area": p["area"], "cuisines": p["cuisines"], "source": p["source"]}
        if distance is not None:
            d["km"] = f"{'' if p['exact'] else 'about '}{distance:.1f}"
        if p["known_for"]:
            d["known_for"] = p["known_for"]
        d["vegetarian"] = {"only": "pure veg", "yes": "has veg options", "no": "mostly non-veg"}.get(p["veg"], "not known")
        if p["price_each"]:
            d["price_each"] = f"around ₹{p['price_each']}"
        elif p.get("price_range"):
            low, high = p["price_range"]
            d["price_each"] = f"₹{low} to ₹{high}" if high else f"from ₹{low}"
        elif p["price_level"]:
            d["price"] = {"low": "cheap", "mid": "mid-range", "high": "expensive"}[p["price_level"]]
        elif price_cap:
            d["price"] = "not known"
        d["hours"] = p["hours"] or "not known"
        for k in ("open_now", "rating", "ratings"):
            if p.get(k) not in (None, ""):
                d[k] = p[k]
        if p.get("newness"):
            d["newness"] = p["newness"]
        if taste:
            d["for_them"] = taste
        if p["key"] in been:
            d["visited"] = ago(been[p["key"]]["at"])
        if p["key"] in suggested:
            d["you_suggested_it"] = ago(suggested[p["key"]])
        return d

    def resolve(self, ref: str) -> dict | None:
        """Find a place by id or by name."""
        ref = (ref or "").strip()
        if ref in self.by_id:
            return self.by_id[ref]
        return next((p for p in self.all if norm(p["name"]) == norm(ref)), None)
