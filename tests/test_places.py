import json

import pytest
import requests

from guide.config import ROOT
from guide.places import is_veg_diet


def names(result):
    return [p["name"] for p in result["places"]]


def visit(memory, places, name, rating=4):
    memory.log_visit("asha", places.resolve(name), "visited", rating)


def test_never_repeats_a_visited_place_unless_asked(memory, places):
    visit(memory, places, "Rayar's Mess")
    result = places.find("asha", "south indian", near="Mylapore", limit=30)
    assert "Rayar's Mess" not in names(result)
    assert "Rayar's Mess" in result["left_out_because_visited"]
    again = places.find("asha", "south indian", near="Mylapore", include_visited=True, limit=30)
    assert "Rayar's Mess" in names(again)


def test_another_branch_counts_as_visited(memory, places):
    visit(memory, places, "Murugan Idli Shop")
    assert "Murugan Idli Shop" not in names(places.find("asha", "idli", limit=30))


def test_a_plan_is_not_a_visit(memory, places):
    memory.log_visit("asha", places.resolve("Rayar's Mess"), "planned")
    assert "Rayar's Mess" in names(places.find("asha", "tiffin", near="Mylapore", limit=30))


def test_always_mixes_in_something_new(memory, places):
    memory.remember("asha", "like", "south indian")
    result = places.find("asha", near="Alwarpet", limit=6)
    kinds = [p["for_them"] for p in result["places"]]
    assert kinds.count("new for them") >= 3
    assert "close to their taste" in kinds


@pytest.mark.parametrize("diet,veg", [
    ("vegetarian", True), ("pure veg", True), ("Jain", True), ("vegan", True),
    ("non-vegetarian", False), ("non veg", False), ("eats everything", False)])
def test_reads_diets(diet, veg):
    assert is_veg_diet(diet) is veg


def test_diet_is_a_hard_rule(memory, places):
    memory.remember("asha", "diet", "vegetarian")
    assert names(places.find("asha", "biryani", limit=30)).count("Sukkubhai Biryani") == 0
    memory.remember("asha", "diet", "eats everything")
    assert "Sukkubhai Biryani" in names(places.find("asha", "biryani", limit=30))
    assert "Sukkubhai Biryani" not in names(places.find("asha", "biryani", vegetarian=True, limit=30))


def test_budget_distance_and_dislikes(memory, places):
    cheap = places.find("asha", max_price_each=250, limit=50)
    assert cheap["places"] and all(p.get("price") != "expensive" for p in cheap["places"])
    near = places.find("asha", near="Velachery", max_km=3, limit=50)
    assert near["places"] and all(float(p["km"].split()[-1]) <= 3 for p in near["places"])
    memory.remember("asha", "dislike", "Korean")
    assert "Aeseo" not in names(places.find("asha", "korean", limit=30))


def test_finds_areas_the_way_people_say_them(places):
    assert places.locate("T. Nagar")[1] == "T Nagar"
    assert places.locate("somewhere on OMR")[1] == "Thoraipakkam"
    assert places.locate("me", (13.0, 80.26)) == ([13.0, 80.26], "where they are")
    assert places.find("asha", near="Bangalore")["area_not_recognised"] == "Bangalore"


def test_says_so_when_nothing_fits(places):
    result = places.find("asha", "ethiopian")
    assert result["places"] == [] and "hint" in result


OSM = {"elements": [
    {"lat": 13.0335, "lon": 80.2690, "tags": {"name": "Rayars Mess", "amenity": "restaurant", "opening_hours": "Mo-Su 07:00-11:00"}},
    {"center": {"lat": 12.98, "lon": 80.22}, "tags": {"name": "Pho Corner", "amenity": "restaurant", "cuisine": "vietnamese;asian"}},
    {"lat": 13.0, "lon": 80.2, "tags": {"amenity": "cafe"}}]}


def test_openstreetmap_adds_places_and_sharpens_known_ones(places, memory, monkeypatch):
    calls = []

    class Reply:
        text = json.dumps(OSM)

        def raise_for_status(self):
            pass

    monkeypatch.setattr(requests, "post", lambda *a, **k: calls.append(1) or Reply())
    places.load_osm()
    places.load_osm()
    assert len(calls) == 1, "the download is cached"
    assert "Pho Corner" in names(places.find("asha", "vietnamese"))
    rayar = [p for p in places.all if p["name"].startswith("Rayar")]
    assert len(rayar) == 1 and rayar[0]["exact"] and rayar[0]["hours"] == "Mo-Su 07:00-11:00"


def test_works_without_openstreetmap(places, monkeypatch):
    def fail(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "post", fail)
    places.load_osm()
    assert places.osm_status == "unavailable" and places.find("asha")["places"]


def test_google_results_keep_stable_ids(places, monkeypatch):
    found = {"places": [{"displayName": {"text": "Seoul Bowl"}, "location": {"latitude": 13.0, "longitude": 80.25},
                         "primaryTypeDisplayName": {"text": "Korean Restaurant"}, "rating": 4.6, "priceLevel": "PRICE_LEVEL_MODERATE",
                         "currentOpeningHours": {"openNow": True}},
                        {"displayName": {"text": "Gone"}, "location": {"latitude": 13.0, "longitude": 80.25}, "businessStatus": "CLOSED_PERMANENTLY"}]}

    class Reply:
        ok, status_code = True, 200

        def raise_for_status(self):
            pass

        def json(self):
            return found

    monkeypatch.setattr(requests, "post", lambda *a, **k: Reply())
    places.google_key = "k"
    first, second = (next(p for p in places.find("asha", "korean", near="Adyar")["places"] if p["name"] == "Seoul Bowl") for _ in range(2))
    assert first["id"] == second["id"] and first["open_now"] is True and first["rating"] == 4.6
    assert not any(p["name"] == "Gone" for p in places.by_id.values())


def test_a_failed_map_server_falls_back_to_the_next_then_to_an_old_copy(places, memory, monkeypatch):
    asked = []

    class Reply:
        text = json.dumps(OSM)

        def __init__(self, ok):
            self.ok = ok

        def raise_for_status(self):
            if not self.ok:
                raise requests.HTTPError("502 Bad Gateway")

    monkeypatch.setattr(requests, "post", lambda url, **k: asked.append(url) or Reply(len(asked) > 1))
    assert places.load_osm() is True and len(set(asked)) == 2
    memory._run("UPDATE cache SET at='2020-01-01T00:00:00+00:00'")
    monkeypatch.setattr(requests, "post", lambda url, **k: Reply(False))
    assert places.load_osm() is False
    assert places.osm_status == "ready" and "Pho Corner" in names(places.find("asha", "vietnamese"))


def test_the_requests_that_failed_in_a_real_chat(places):
    burgers = places.find("asha", "burgers", near="T Nagar")
    assert len(burgers["places"]) == 8 and all("burgers" in p["cuisines"] for p in burgers["places"])
    assert len(places.find("asha", "punjabi cuisine", near="T Nagar")["places"]) >= 4
    punjabi = places.find("asha", "punjabi cuisine", near="Chennai")
    assert len(punjabi["places"]) == 8 and all("punjabi" in p["cuisines"] for p in punjabi["places"])
    assert places.find("asha", "different cuisines, new food to try", near="T Nagar")["total_matches"] > 20
    spicy = places.find("asha", "spicy non veg", near="T Nagar")
    assert len(spicy["places"]) >= 6 and all(p["vegetarian"] != "pure veg" for p in spicy["places"])
    assert places.find("asha", "burgers", near="Chennai", max_km=30)["searched_around"] == "all of Chennai"


def test_north_indian_is_not_south_indian(places):
    assert all("north indian" in p["cuisines"] for p in places.find("asha", "north indian")["places"])


def test_looks_further_when_an_area_has_too_little(places):
    result = places.find("asha", "korean", near="Tambaram", max_km=3)
    assert "widened" in result and len(result["places"]) >= 3


def test_admits_when_it_only_has_something_similar(places):
    result = places.find("asha", "vietnamese")
    assert "only_similar" in result and "offer_styles" in result["hint"]


def test_style_cards_only_offer_what_exists(memory, places):
    memory.remember("asha", "diet", "vegetarian")
    cards = places.styles("asha")
    assert 6 <= len(cards) <= 9
    for c in cards:
        assert places.find("asha", c["label"], limit=50)["total_matches"] >= c["count"] >= 3
        assert (ROOT / "static" / "art" / f"{c['art']}.webp").exists()


def test_google_photos_are_fetched_without_exposing_the_key(places, monkeypatch):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"photoUri": "https://lh3.googleusercontent.com/x"}

    sent = []
    monkeypatch.setattr(requests, "get", lambda url, **k: sent.append((url, k)) or Reply())
    places.google_key = "secret"
    p = {"photo": {"name": "places/1/photos/2", "authorAttributions": [{"displayName": "Ravi"}]}}
    places.add_photos([p])
    assert p["image"].startswith("https://lh3") and p["photo_by"] == "Ravi" and "secret" not in sent[0][0]


def test_google_stops_before_the_free_allowance_ends(memory):
    assert [memory.count_use("photo", 2) for _ in range(4)] == [True, True, False, False]
    assert memory.count_use("search", 2)


def test_a_demo_key_works_without_photos(places, monkeypatch):
    asked = []

    class Reply:
        text = "photos are not allowed"

        def __init__(self, ok):
            self.ok, self.status_code = ok, 200 if ok else 403

        def raise_for_status(self):
            if not self.ok:
                raise requests.HTTPError(self.text)

        def json(self):
            return {"places": [{"displayName": {"text": "Seoul Bowl"}, "location": {"latitude": 13.0, "longitude": 80.25}}]}

    def post(url, headers, **k):
        asked.append(headers["X-Goog-FieldMask"])
        return Reply("photos" not in asked[-1])

    monkeypatch.setattr(requests, "post", post)
    places.google_key = "demo"
    for _ in range(2):
        assert "Seoul Bowl" in names(places.find("asha", "seoul"))
    assert len(asked) == 3 and not places.google_problem
    monkeypatch.setattr(requests, "post", lambda *a, **k: Reply(False))
    places.google_basic = False
    assert places.find("asha", "burgers")["places"] and "403" in places.google_problem


def test_a_google_result_counts_even_if_its_name_does_not_say_so(places, monkeypatch):
    found = places._register({**{k: v for k, v in places.all[0].items() if k != "id"}, "key": "sharmas|t nagar", "name": "Sharma's Kitchen", "cuisines": ["north indian"],
                              "known_for": "", "veg": "yes", "at": [13.04, 80.23], "curated": False})
    monkeypatch.setattr(places, "google", lambda *a: [found])
    places.google_key = "k"
    assert "Sharma's Kitchen" in names(places.find("asha", "punjabi", near="T Nagar"))


@pytest.mark.parametrize("search, expected", [
    ({"query": "punjabi", "google_search": "authentic non-veg Punjabi restaurants", "near": "Adyar"},
     "authentic non-veg Punjabi restaurants in Adyar, Chennai"),
    ({"query": "burgers"}, "burgers restaurants in Chennai"),
    ({"near": "me", "here": [13.0, 80.25]}, "restaurants in Chennai"),
    ({"query": "biryani", "near": "Adyar", "vegetarian": True}, "vegetarian biryani restaurants in Adyar, Chennai"),
])
def test_google_gets_a_full_search_phrase(places, monkeypatch, search, expected):
    sent = []

    def post(*a, json, **k):
        sent.append(json["textQuery"])
        raise requests.ConnectionError("stop here")

    monkeypatch.setattr(requests, "post", post)
    places.google_key = "k"
    places.find("asha", **search)
    assert sent[0] == expected
