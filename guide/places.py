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
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import requests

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
GOOGLE_MONTHLY = 6500  # searches, and photos, a month. Google gives 7,000 of each free in India.


def km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def is_veg_diet(text: str) -> bool:
    text = text.lower()
    if any(w in text for w in ("non veg", "non-veg", "nonveg", "not veg")):
        return False
    return any(w in text for w in VEG_DIETS)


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
        self.google_basic = False  # a free demo key may refuse photos and other content from Google's users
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
        """Turn "me", an area or a known place into a point. Returns (point, label)."""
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
    def google(self, search: str, at, max_km: float, veg: bool, area: str = "") -> list[dict]:
        fields = ("id,displayName,formattedAddress,location,rating,userRatingCount,priceLevel,primaryTypeDisplayName,"
                  "servesVegetarianFood,currentOpeningHours.openNow,currentOpeningHours.weekdayDescriptions,"
                  "editorialSummary,googleMapsUri,businessStatus,photos.name,photos.authorAttributions")
        if veg and "veg" not in norm(search):
            search = f"vegetarian {search}"
        body = {
            "textQuery": f"{search} in {area + ', ' if area else ''}{self.city['city']}",
            "pageSize": 20,
            "locationBias": {"circle": {"center": {"latitude": at[0], "longitude": at[1]},
                                        "radius": min(max_km, 50) * 1000.0}},
        }
        def ask():
            wanted = [f for f in fields.split(",") if not (self.google_basic and f.startswith(("photos", "editorialSummary")))]
            return requests.post(GOOGLE, json=body, timeout=8, headers={
                "X-Goog-Api-Key": self.google_key, "X-Goog-FieldMask": ",".join("places." + f for f in wanted)})

        r = ask()
        if r.status_code in (400, 403) and not self.google_basic:
            self.google_basic = True
            r = ask()
            self.google_basic = r.ok  # otherwise the key itself is the problem
        self.google_problem = "" if r.ok else f"Google answered {r.status_code}: {r.text[:300]}"
        r.raise_for_status()
        out = []
        for g in r.json().get("places", []):
            if g.get("businessStatus", "OPERATIONAL") != "OPERATIONAL":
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
            }
            with self._lock:
                old = next((p for p in self.by_id.values() if p["key"] == fresh["key"]), None)
                if old:
                    old.update({k: v for k, v in fresh.items()
                                if v not in (None, "", []) and not (old["curated"] and k in ("cuisines", "known_for", "curated", "source"))})
                    out.append(old)
                else:
                    out.append(self._register(fresh))
        return out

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
        return {
            "veg": vegetarian or any(is_veg_diet(f["value"]) for f in facts if f["kind"] == "diet"),
            "non_veg": non_vegetarian,
            "dislikes": {norm(f["value"]) for f in facts if f["kind"] == "dislike"},
            "likes": {w for f in facts if f["kind"] == "like" for w in words(f["value"])},
            "tried": {c for v in been for c in v["cuisines"].split(",") if c},
            "been": {v["place_key"]: v for v in been},
            "been_names": {norm(v["name"]) for v in been},  # another branch of the same place isn't new
            "no": {v["place_key"] for v in no},
        }

    @staticmethod
    def _allowed(p: dict, taste: dict, max_price: float | None = None) -> bool:
        if taste["veg"] and p["veg"] == "no" or taste["non_veg"] and p["veg"] == "only":
            return False
        price = p["price_each"] or LEVEL_PRICE.get(p["price_level"])
        if max_price and price and price > max_price:
            return False
        return p["key"] not in taste["no"] and not any(norm(c) in taste["dislikes"] for c in p["cuisines"])

    def find(self, person: str, query: str = "", google_search: str = "", near: str | None = None, here=None, max_km: float | None = None,
             vegetarian: bool = False, non_vegetarian: bool = False, max_price_each: float | None = None,
             include_visited: bool = False, limit: int = 8) -> dict:
        if any(w in ("veg", "vegetarian") for w in norm(query).split()):
            vegetarian, non_vegetarian = vegetarian or is_veg_diet(query), non_vegetarian or not is_veg_diet(query)
        taste = self._taste(person, vegetarian, non_vegetarian)
        veg, been = taste["veg"], taste["been"]
        suggested = self.memory.recently_suggested(person)

        at, label = self.locate(near, here)
        unknown_area = bool(near) and at is None and norm(near) not in EVERYWHERE | {norm(self.city["city"])}
        origin = at or self.city["center"]
        reach = max_km or (6 if at else 40)

        pool, ids = list(self.all), set()
        if self.google_key and self.memory.count_use("google search", GOOGLE_MONTHLY):
            try:
                search = google_search.strip() or f"{query} restaurants".strip()
                area = label if label in self.areas else ""
                found = self.google(search, origin, reach, veg, area)
                ids = {id(p) for p in found}
                pool = found + [p for p in pool if id(p) not in ids]
            except requests.RequestException as e:
                log.warning("Google Places search failed: %s", type(e).__name__)
        wanted = self._wanted(query, pool)

        rng = random.Random(f"{person}{date.today()}{query}")
        hidden, scored = [], []
        for p in pool:
            if not self._allowed(p, taste, max_price_each):
                continue
            match, direct = self._match(p, wanted)
            if wanted and id(p) in ids and not direct:
                # Google searches menus and reviews too, so trust it even if the name doesn't say so.
                match, direct = 0.8, True
            if wanted and not match:
                continue
            distance = km(origin, p["at"])
            if not include_visited and (p["key"] in been or norm(p["name"]) in taste["been_names"]):
                if distance <= reach:
                    hidden.append(p["name"])
                continue
            score = match * 3 + rng.random() - (0 if direct else 4)
            score += 1.5 if p["curated"] else 0
            score += (p.get("rating") or 0) / 2.5
            score += 0.5 if p["cuisines"] else -1
            score -= distance / (4 if at else 40)
            score -= 2.5 if p["key"] in suggested else 0
            score -= 0.8 if veg and p["veg"] == "unknown" else 0
            score -= 0.3 if max_price_each and not (p["price_each"] or p["price_level"]) else 0
            familiar = any(c in taste["tried"] or set(words(c)) & taste["likes"] for c in p["cuisines"])
            scored.append((score, familiar, distance, p, direct))
        if sum(s[4] for s in scored) >= FEW:
            scored = [s for s in scored if s[4]]
        scored.sort(key=lambda s: -s[0])
        inside = [s for s in scored if s[2] <= reach]
        # Better to offer something further away, and say so, than next to nothing.
        widened = len(inside) < FEW and len(scored) > len(inside)
        if not widened:
            scored = inside

        # Without this, someone who likes dosa would only ever be shown dosa.
        close = [s for s in scored if s[1]]
        fresh = [s for s in scored if not s[1]]
        n_fresh = min(len(fresh), max(limit // 2, limit - len(close)))
        chosen = sorted(close[: limit - n_fresh] + fresh[:n_fresh], key=lambda s: -s[0])
        knows_taste = bool(taste["tried"] or taste["likes"])
        direct = sum(s[4] for s in scored)
        few = direct < FEW
        return {
            "searched_around": label or f"all of {self.city['city']}",
            **({"area_not_recognised": near} if unknown_area else {}),
            **({"widened": f"Only {len(inside)} within {reach:g} km, so this covers the whole city. Say it's further."} if widened else {}),
            "distance_is": "straight line" if at else "not given, because no starting point is known",
            "places": [self.describe(p, d if at else None, been, suggested,
                                     ("close to their taste" if f else "new for them") if knows_taste else None, price_cap=max_price_each)
                       for _, f, d, p, _ in chosen],
            "total_matches": len(scored),
            **({"only_similar": f"{len(scored) - direct} of these aren't really that, just the nearest thing."} if direct < len(scored) else {}),
            "left_out_because_visited": hidden[:10],
            **({"hint": f"{'Little' if direct else 'Nothing'} fits. Be honest about that in a few words, then use "
                        "offer_styles so they can pick a direction."} if few else {}),
        }

    def styles(self, person: str, near: str | None = None, here=None, max_km: float | None = None,
               vegetarian: bool = False, non_vegetarian: bool = False, limit: int = 9) -> list[dict]:
        """Kinds of food that have enough places for this person to choose from, the least tried first."""
        taste = self._taste(person, vegetarian, non_vegetarian)
        at, _ = self.locate(near, here)
        pool = [p for p in self.all if self._allowed(p, taste) and p["key"] not in taste["been"]
                and (not (at and max_km) or km(at, p["at"]) <= max_km)]
        out = []
        for s in STYLES:
            count = sum(any(c in s.cuisines for c in p["cuisines"]) for p in pool)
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
        elif p["price_level"]:
            d["price"] = {"low": "cheap", "mid": "mid-range", "high": "expensive"}[p["price_level"]]
        elif price_cap:
            d["price"] = "not known"
        d["hours"] = p["hours"] or "not known"
        for k in ("open_now", "rating"):
            if p.get(k) is not None:
                d[k] = p[k]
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
