import time
import json
import random

import pytest
import requests

from guide.config import ROOT
from guide.memory import norm
from guide.places import goes_by, is_veg_diet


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
    assert len(burgers["places"]) == 8 and all("burgers" in p["cuisines"] for p in burgers["places"][:7])
    assert len(set(names(burgers))) == 8  # one branch of each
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
    assert len(asked) == 5 and not places.google_problem
    monkeypatch.setattr(requests, "post", lambda *a, **k: Reply(False))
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


def google_place(name, at=(13.0067, 80.257), **extra):
    return {"displayName": {"text": name}, "location": {"latitude": at[0], "longitude": at[1]},
            "primaryTypeDisplayName": {"text": "Cafe"}, **extra}


def review(text, when="2 weeks ago", at="2099-01-01T00:00:00Z"):
    return {"text": {"text": text}, "rating": 5, "relativePublishTimeDescription": when, "publishTime": at,
            "authorAttribution": {"displayName": "A Reviewer"}}


@pytest.fixture
def google(places, monkeypatch):
    """A stand-in for Google. Tests fill in `answers`: a function from the search body to the reply."""
    class Google:
        answers, asked = staticmethod(lambda body: {"places": []}), []

    class Reply:
        ok, status_code = True, 200

        def __init__(self, body):
            self.json = lambda: body

        def raise_for_status(self):
            pass

    def post(*a, json, headers, **k):
        Google.asked.append((json, headers["X-Goog-FieldMask"]))
        return Reply(Google.answers(json))

    Google.asked = []
    monkeypatch.setattr(requests, "post", post)
    places.google_key = "k"
    return Google


def test_the_reviews_that_fit_the_search_come_back(places, google):
    google.answers = lambda body: {
        "places": [google_place("Gone", businessStatus="CLOSED_PERMANENTLY"), google_place("Quiet Beans", rating=4.6, userRatingCount=900)],
        "contextualContents": [{"reviews": [review("Wrong place")]}, {"reviews": [review("I work here for hours")]}]}
    found = next(p for p in places.find("asha", "cafe", google_search="cafes to work from")["places"] if p["name"] == "Quiet Beans")
    assert "I work here for hours" in found["reviewers_say"] and "Wrong place" not in str(found)


def test_checking_a_place_asks_google_with_the_question(places, google):
    google.answers = lambda body: {"places": [google_place(
        "Quiet Beans", reviews=[review("Lovely cake", "a year ago")], priceRange={"startPrice": {"units": "400"}, "endPrice": {"units": "1600"}},
        outdoorSeating=True, restroom=False, reviewSummary={"text": {"text": "People like the cake."}})],
        "contextualContents": [{"reviews": [review("Ample parking behind")]}]}
    place = places.google("cafe", [13.0067, 80.257], 6, False)[0]
    facts = places.check(place, "parking")
    assert google.asked[-1][0]["textQuery"].startswith("Quiet Beans parking")
    assert "Ample parking" in facts["reviews"][0] and "a year ago" in facts["reviews"][1]
    assert facts["price_each"] == "₹400 to ₹1600" and facts["has"] == ["outdoor seating"] and facts["does_not_have"] == ["restroom"]


def test_checking_works_without_google(places):
    facts = places.check(places.resolve("Double Roti"), "is it loud")
    assert facts["reviews"] == "none available" and facts["cuisines"]


def test_new_and_upcoming_places(places, google):
    google.answers = lambda body: {"places": [
        google_place("Old Hand", userRatingCount=2000, reviews=[review("ok")]),
        google_place("Fresh Cup", userRatingCount=12, reviews=[review("Just opened!")]),
        google_place("Quiet Oldie", userRatingCount=12, reviews=[review("ok", at="2019-01-01T00:00:00Z")]),
        google_place("Next Month", businessStatus="FUTURE_OPENING", openingDate={"year": 2027, "month": 1})]}
    found = {p["name"]: p.get("newness") for p in places.find("asha", "cafe", newly_opened=True, limit=40)["places"]}
    assert "looks new" in found["Fresh Cup"] and "opens 1/2027" in found["Next Month"]
    assert not found.get("Old Hand") and not found.get("Quiet Oldie")
    assert google.asked[0][0]["includeFutureOpeningBusinesses"]
    google.answers = lambda body: {"places": [google_place("Later", businessStatus="FUTURE_OPENING")]}
    assert "Later" not in names(places.find("asha", "cafe", google_search="later", limit=60))


def test_the_city_is_named_once(places, google):
    places.find("asha", "cafe", google_search="hidden gem cafes all over Chennai")
    assert google.asked[0][0]["textQuery"] == "hidden gem cafes in Chennai"


def test_places_already_shown_stay_away(places):
    first = places.find("asha", "burgers")
    again = places.find("asha", "burgers", seen=frozenset(map(norm, names(first))))
    assert again["places"] and not set(names(first)) & set(names(again))


def test_not_much_indian_food_is_understood(memory, places):
    memory.remember("asha", "dislike", "not much Indian food, prefers continental")
    top = places.find("asha", "")["places"]
    assert not any({"south indian", "north indian", "indian", "biryani"} & set(p["cuisines"]) for p in top)
    assert all("biryani" in p["cuisines"] for p in places.find("asha", "biryani")["places"])


def test_a_rating_from_many_people_counts_for_more():
    from guide.mixer import quality
    assert quality({"rating": 4.6, "ratings": 2000}) > quality({"rating": 5.0, "ratings": 3}) > quality({"rating": 3.6, "ratings": 900})


def kinds(places, result):
    return {p["name"]: places.by_id[p["id"]]["cuisines"] for p in result["places"]}


def test_a_twist_waits_until_they_are_open_to_ideas(places, google):
    twist = dict(google_search="burger places", twist_search="korean burger places")
    places.find("asha", "burgers", **twist)
    assert len(google.asked) == 1  # one kind of food, first ask: stay with it
    google.asked.clear()
    places.find("asha", "", google_search="fun restaurants", twist_search="korean restaurants")
    assert [a[0]["textQuery"] for a in google.asked] == ["fun restaurants in Chennai", "korean restaurants in Chennai"]
    google.asked.clear()
    places.find("asha", "", google_search="fun restaurants", twist_search="korean restaurants", adventure="safe")
    assert len(google.asked) == 1


def test_a_twist_never_takes_over(memory, places):
    memory.remember("asha", "like", "seafood")
    seafood = places.find("asha", "seafood", limit=50)
    seen = frozenset(norm(n) for n in names(seafood)[1:])  # one left
    after = kinds(places, places.find("asha", "seafood", twist_search="italian seafood", seen=seen))
    assert 1 <= sum("seafood" not in c for c in after.values()) <= 2
    open_ended = places.find("asha", "", twist_search="korean restaurants")
    assert 1 <= sum("twist" in p.get("lane", "") for p in open_ended["places"]) <= 2


def test_a_twist_respects_a_vegetarian(memory, places):
    memory.remember("asha", "diet", "vegetarian")
    for p in places.find("asha", "", twist_search="korean restaurants")["places"]:
        assert "twist" not in p.get("lane", "") or places.by_id[p["id"]]["veg"] in ("yes", "only")


def test_hidden_gems_are_marked(places, google):
    google.answers = lambda body: {"places": [google_place(f"Famous {i}", rating=4.7, userRatingCount=5000) for i in range(12)]
                                   + [google_place("Tiny Gem", rating=4.5, userRatingCount=90)]}
    found = {p["name"]: p.get("lane", "") for p in places.find("asha", "", google_search="cafes")["places"]}
    assert "hidden gem" in found["Tiny Gem"]


def test_sparks_are_near_their_taste_but_new(memory, places):
    memory.remember("asha", "like", "korean")
    drawn = {s for i in range(30) for s in places.sparks("asha", random.Random(i))}
    assert drawn and drawn <= {"japanese", "vietnamese", "mexican", "chinese"}
    assert len(places.sparks("someone new")) == 3


def test_new_places_never_include_old_ones(places, google):
    google.answers = lambda body: {"places": [google_place("Old Hand", userRatingCount=2000), google_place("Few Know", userRatingCount=40)]}
    found = places.find("asha", "cafe", newly_opened=True)["places"]
    assert [p["name"] for p in found] == ["Few Know"] and "may be new" in found[0]["newness"]
    assert "newness" not in str(places.find("asha", "cafe")["places"])


def test_looking_up_names_from_the_web(places, google):
    spots = {"Royal Garage Café": (12.86, 80.24), "Kosmo": (13.03, 80.25)}
    google.answers = lambda body: {"places": [google_place(n, at, userRatingCount=5000 if n == "Kosmo" else 700)
                                              for n, at in spots.items() if n.split()[0] in body["textQuery"]] + [google_place("Other", userRatingCount=9)]}
    got = places.find("asha", "cafe", near="Adyar", newly_opened=True, names=["Royal Garage Cafe", "Kosmo", "Nowhere"])
    assert [p["name"] for p in got["places"]] == ["Royal Garage Café"] and "web" in got["places"][0]["newness"]
    assert got["not_found"] == ["Kosmo", "Nowhere"]


def test_distance_from_an_area_is_not_distance_from_the_person(places):
    assert "from Mylapore. You don't know" in places.find("asha", "tiffin", near="Mylapore")["distance_is"]
    assert places.find("asha", "tiffin", near="me", here=[13.03, 80.27])["distance_is"] == "straight line from where they are"


def test_searches_side_by_side_can_all_be_refused(places, monkeypatch):
    class No:
        ok, status_code, text = False, 403, "no"

        def raise_for_status(self):
            raise requests.HTTPError("403")

    monkeypatch.setattr(requests, "post", lambda *a, **k: time.sleep(0.005) or No())
    places.google_key = "k"
    places.find("asha", "cafe", names=["Double Roti", "Kosmo", "A1", "B2", "C3", "D4"])  # must not raise
    assert len(places.google_fields) == 1 and "403" in places.google_problem


def test_a_diet_is_a_rule_and_not_points(places, google):
    google.answers = lambda body: {"places": [google_place(f"Green {i}", servesVegetarianFood=True, rating=4.0, userRatingCount=50) for i in range(sure)]
                                   + [google_place("Maybe", rating=5.0, userRatingCount=5000)]}
    sure = 5
    got = places.find("asha", "cafe", google_search="cafes", near="Adyar", vegetarian=True, limit=30)
    assert all(p["vegetarian"] != "not known" for p in got["places"])
    told = {}
    places.find("asha", "zzz", google_search="zzz", near="Adyar", vegetarian=True, tell=told.update)
    assert not any("egetarian" in why for p in told["picks"] for why, _ in p["parts"])
    # With too few that are sure, the rest are offered, and the AI is told that it's not known.
    sure = 1
    places.by_id.clear()
    few = places.find("asha", "qqq", google_search="qqq", near="Adyar", vegetarian=True)["places"]
    assert {p["name"]: p["vegetarian"] for p in few}["Maybe"] == "not known"


@pytest.mark.parametrize("name, said, same", [
    ("Domino's Pizza | T. Nagar, Chennai", "dominos", True), ("Domino’s", "Domino's", True), ("The Pizza Hut", "pizza hut", True),
    ("Pizza Hut | Ashok Nagar", "Pizza Hut", True), ("Pizza Republic", "Pizza Hut", False), ("Ramen House", "Ram", False), ("Madras Crust", "crust", False)])
def test_a_place_is_known_by_what_people_call_it(name, said, same):
    assert goes_by(name, said) is same
