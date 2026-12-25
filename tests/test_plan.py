import json
import threading

import pytest

from guide import plan
from guide.report import report
from tests.test_agent import tool_results

PLAN = ("plan_stops", {"say_first": "On it.", "stops": [{"what": "Biryani"}, {"what": "Dessert", "query": "dessert"}]})


def place(id, x):
    return {"id": id, "at": [13.0, 80.0 + x / 108.4]}  # x is kilometres to the east


def chosen(guide):
    return [s["chosen"] for s in guide.screen["stops"]]


def ids(guide, stop):
    return [i["place"]["id"] for i in guide.screen["stops"][stop]["items"]]


def test_the_combination_weighs_rank_against_travel():
    near, far, home = place("near", 1), place("far", 9), place("home", 0)
    assert plan.together([[home], [far, near]]) == [home, near]
    assert plan.together([[home], [place("a", 1.2), near]])[1]["id"] == "a"  # a tiny detour isn't worth a worse place
    assert plan.together([[home], [home, near]]) == [home, near]  # never the same place twice
    assert plan.together([[], [far]]) == [None, far]
    assert plan.together([[home, far], [place("b", 9)]], {0: home})[0] is home


def test_every_stop_is_searched_at_the_same_time(claude, guide, ask, monkeypatch):
    both, find = threading.Barrier(2, timeout=5), guide.places.find

    def slow(*args, **kwargs):
        if not kwargs.get("near"):
            both.wait()  # fails unless the two searches run together
        return find(*args, **kwargs)
    monkeypatch.setattr(guide.places, "find", slow)
    claude.script = [[PLAN], ["There you go."]]
    ask("biryani and some desserts")
    got = tool_results(claude.requests[1])[0]
    assert [s["what"] for s in got["stops"]] == ["Biryani", "Dessert"] and guide.screen["kind"] == "plan"
    by_id = guide.places.by_id
    assert "biryani" in by_id[ids(guide, 0)[0]]["cuisines"] or "biryani" in by_id[ids(guide, 0)[0]]["known_for"].lower()
    assert len(got["goes_well_together"]) == 2 and float(got["km_between_them_in_all"].split()[1].strip(",")) <= plan.FAR
    assert {"find_stop", "plan_stops"} <= {s.get("tool") for s in guide.traces[-1].snapshot()["steps"]}


def test_picking_and_going_costs_no_ai_until_the_end(claude, guide, ask, memory):
    claude.script = [[PLAN], ["Here."], ["Enjoy!"]]
    ask("biryani and dessert")
    a, b = ids(guide, 0)[1], ids(guide, 1)[0]
    assert guide.tap("picks", picks={"0": a, "1": None}) is None and chosen(guide) == [a, None]
    assert guide.tap("picks", picks={"0": "p99999", "1": b}) is None and chosen(guide) == [a, b]
    assert len(claude.requests) == 2
    assert guide.tap("plan", picks={"0": a, "1": b})
    guide._thread.join(10)
    assert guide.screen["kind"] == "route" and [i["place"]["id"] for i in guide.screen["items"]] == [a, b]
    assert {v["name"] for v in memory.visits("asha")} == {guide.places.by_id[i]["name"] for i in (a, b)}
    assert "I'll go with this plan" in json.dumps(claude.requests[2]["body"]["messages"][-1])


def test_choosing_by_voice(claude, guide, ask, memory):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    a, b = ids(guide, 0)[0], ids(guide, 1)[2]
    claude.script = [[("update_plan", {"picks": [{"stop": 1, "place_id": a}]})], ["Good."], [("update_plan", {"picks": [{"stop": 2, "place_id": "p1x"}]})], ["Hm."],
                     [("update_plan", {"picks": [{"stop": 2, "place_id": b}], "go": True})], ["Done."]]
    ask("the first biryani one")
    assert chosen(guide) == [a, None] and tool_results(claude.requests[3])[0]["still_to_choose"] == ["Dessert"]
    ask("and that one")
    assert "error" in tool_results(claude.requests[5])[0] and f"they chose {guide.places.by_id[a]['name']}" in json.dumps(claude.requests[4]["body"]["messages"][-1])
    ask("yes, go")
    assert guide.screen["kind"] == "route" and len(memory.visits("asha")) == 2
    assert "Updated the plan" in report(memory, "asha", guide.settings, guide.places)


def test_one_stop_changes_and_the_other_stays(claude, guide, ask):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    first, before = ids(guide, 0), set(ids(guide, 1))
    guide.tap("picks", picks={"0": first[1]})
    claude.script = [[("plan_stops", {"say_first": "Sure.", "stops": [{"what": "Biryani", "keep": True}, {"what": "Dessert"}], "more": True})], ["Look."]]
    ask("show me other dessert places")
    assert ids(guide, 0) == first and chosen(guide) == [first[1], None]
    new = [i["place"]["id"] for i in guide.screen["stops"][1]["items"] if not i.get("older")]
    assert new and not before & set(new) and ids(guide, 1) == new + [i for i in ids(guide, 1) if i in before] and before <= set(ids(guide, 1))


def test_turning_a_place_down_takes_it_out_of_its_stop(claude, guide, ask):
    claude.script = [[PLAN], ["Here."], ["Fair enough."]]
    ask("biryani and dessert")
    gone = ids(guide, 0)[0]
    guide.tap("picks", picks={"0": gone})
    guide.tap("no", place_id=gone)
    guide._thread.join(10)
    assert gone not in ids(guide, 0) and chosen(guide)[0] is None


def test_looking_closer_is_asked_with_the_place(claude, guide, ask):
    claude.script = [[PLAN], ["Here."], ["Okay."]]
    ask("biryani and dessert")
    a = ids(guide, 0)[0]
    guide.tap("closer", stop=1, place_id=a)
    guide._thread.join(10)
    assert f"near set to {a}" in json.dumps(claude.requests[2]["body"]["messages"][-1])


@pytest.mark.parametrize("stops", [[{"what": "Biryani"}], [{"what": "x"}] * 9])
def test_a_plan_needs_two_to_eight_stops(claude, guide, ask, stops):
    claude.script = [[("plan_stops", {"say_first": "Hm.", "stops": stops})], ["Okay."]]
    ask("plan")
    assert "error" in tool_results(claude.requests[1])[0] and guide.screen is None


def test_a_stop_with_nothing_is_said_so(claude, guide, ask):
    claude.script = [[("plan_stops", {"say_first": "Hm.", "stops": [{"what": "Biryani"}, {"what": "Qwertyuiop"}]})], ["Only one."]]
    ask("biryani and qwertyuiop")
    got = tool_results(claude.requests[1])[0]
    assert got["stops"][1]["places"] == [] and len(got["goes_well_together"]) == 1


# Plans aren't about any one food. Each of these is a different reason to need several places.
@pytest.mark.parametrize("plan_for, wanted", [
    ({"stops": [{"what": "Breakfast", "query": "tiffin", "near": "Mylapore"}, {"what": "Coffee", "near": "Anna Nagar"}]}, {1: ("area", {"Anna Nagar", "Kilpauk", "Aminjikarai"})}),
    ({"stops": [{"what": "Lunch", "query": "south indian", "vegetarian": True}, {"what": "Dinner", "query": "kebab", "non_vegetarian": True}]}, {0: ("veg", {"yes", "only", "unknown"}), 1: ("veg", {"no", "yes", "unknown"})}),
    ({"stops": [{"what": w} for w in ("Dosa", "Coffee", "Chaat", "Pizza", "Momo", "Ice cream", "Burger", "Sushi")]}, {}),
    ({"near": "Adyar", "stops": [{"what": "Quiet place to work", "query": "cafe"}, {"what": "Dinner", "query": ""}]}, {}),
    ({"stops": [{"what": "Biryani"}] * 3}, {}),
])
def test_any_mix_of_places_can_be_a_plan(claude, guide, ask, plan_for, wanted):
    claude.script = [[("plan_stops", {"say_first": "On it.", **plan_for})], ["There."]]
    ask("plan it")
    picked = [guide.places.by_id[s["suggested"]] for s in guide.screen["stops"]]
    assert len(picked) == len(plan_for["stops"]) and len({p["id"] for p in picked}) == len(picked)
    for stop, (field, fine) in wanted.items():
        assert picked[stop][field] in fine, picked[stop]


def test_the_same_food_at_several_stops_is_searched_once(claude, guide, ask, monkeypatch):
    asked, find = [], guide.places.find
    monkeypatch.setattr(guide.places, "find", lambda *a, **k: asked.append(k["query"]) or find(*a, **k))
    claude.script = [[("plan_stops", {"say_first": "On it.", "near": "T Nagar", "stops": [{"what": "Dosa"}, {"what": "Dosa"}, {"what": "Coffee"}]})], ["There."]]
    ask("two dosa places and a coffee")
    assert sorted(asked) == ["Coffee", "Dosa"]


def test_a_new_place_can_be_one_stop(claude, guide, ask, monkeypatch):
    monkeypatch.setattr("guide.agent.web.search", lambda *a: ("Names: Kosmo Cafe\nIt opened in Alwarpet.", ["x.com"], 0.01))
    claude.script = [[("plan_stops", {"say_first": "On it.", "stops": [{"what": "New cafe", "query": "cafe", "newly_opened": True}, {"what": "Dinner", "query": "chinese"}]})], ["There."]]
    ask("a cafe that just opened, then chinese")
    assert guide.screen["stops"][0]["items"][0]["place"]["name"] == "Kosmo Cafe" and guide.screen["stops"][1]["items"]


def test_asking_for_others_changes_that_stop_and_keeps_the_plan(claude, guide, ask):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    first, before = ids(guide, 0), set(ids(guide, 1))
    guide.tap("picks", picks={"0": first[1], "1": ids(guide, 1)[0]})
    # The AI may use an ordinary search here. It did in a real test, and the plan was gone.
    claude.script = [[("find_places", {"say_first": "Sure.", "query": "desserts", "more": True})], ["Look."]]
    ask("show me other dessert places")
    assert guide.screen["kind"] == "plan" and ids(guide, 0) == first and chosen(guide) == [first[1], None]
    new = [i["place"]["id"] for i in guide.screen["stops"][1]["items"] if not i.get("older")]
    assert new and not before & set(new) and ids(guide, 1) == new + [i for i in ids(guide, 1) if i in before] and before <= set(ids(guide, 1))
    claude.script = [[("find_places", {"say_first": "Sure.", "query": "sushi"})], ["Look."]]
    ask("actually, just sushi")
    assert guide.screen["kind"] == "places"


def test_it_leaves_the_choice_to_them(claude, guide, ask):
    def grab(body):
        s = json.loads(body["messages"][-1]["content"][0]["content"])["stops"]
        return [("update_plan", {"picks": [{"stop": 1, "place_id": s[0]["places"][0]["id"]}], "go": True}),
                ("show", {"kind": "route", "items": [{"place_id": s[0]["places"][0]["id"], "why": "x"}]})]
    claude.script = [[PLAN], grab, ["Here."]]
    ask("biryani and dessert")
    assert guide.screen["kind"] == "plan" and chosen(guide) == [None, None]
    marked, shown = tool_results(claude.requests[2])
    assert marked["marked_as_your_picks"] and "error" in shown and guide.screen["stops"][0]["suggested"] == ids(guide, 0)[0]


def test_distances_are_true_for_any_pair_it_may_name(claude, guide, ask):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    one, two = tool_results(claude.requests[1])[0]["stops"]
    at = {p["id"]: guide.places.by_id[p["id"]]["at"] for p in one["places"] + two["places"]}
    for p in two["places"]:
        assert p["km_from_stop_before"] == {b["name"]: round(plan.km(at[b["id"]], at[p["id"]]), 1) for b in one["places"]}


@pytest.mark.parametrize("said, kept", [("snacks and dinner", False), ("chinese snacks and dinner", True), ("surprise me with snacks and dinner", True)])
def test_a_cuisine_nobody_asked_for_stays_out(claude, guide, ask, monkeypatch, said, kept):
    asked, find = [], guide.places.find
    monkeypatch.setattr(guide.places, "sparks", lambda *a: ["chinese"])
    monkeypatch.setattr(guide.places, "find", lambda *a, **k: asked.append(k["google_search"]) or find(*a, **k))
    claude.script = [[("plan_stops", {"say_first": "On it.", "near": "T Nagar", "stops": [{"what": "Snacks", "google_search": "Chinese snacks cafe"}, {"what": "Dinner"}]})], ["There."]]
    ask(said)
    assert ("Chinese snacks cafe" if kept else "snacks cafe") in asked


def test_a_saved_plan_is_never_called_a_problem(claude, guide, ask):
    claude.script = [[PLAN], ["Here."], [("update_plan", {"picks": [], "go": True})], ["Enjoy!"]]
    ask("biryani and dessert")
    guide.tap("plan", picks={"0": ids(guide, 0)[0], "1": ids(guide, 1)[6]})  # the seventh place, which the AI wasn't told about
    guide._thread.join(10)
    assert "no tool is needed" in json.dumps(claude.requests[2]["body"]["messages"][-1])
    assert tool_results(claude.requests[3])[0]["ok"] and guide.screen["kind"] == "route"


def test_a_stop_can_be_opened_without_searching_again(claude, guide, ask):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    before, was = ids(guide, 1), guide.screen["id"]
    claude.script = [[("update_plan", {"picks": [], "open": 2})], ["There."]]
    ask("where are the other options for dessert?")
    assert guide.screen["open"] == 1 and guide.screen["id"] != was and ids(guide, 1) == before


def test_planning_again_loses_nothing(claude, guide, ask):
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    before = set(ids(guide, 0)) | set(ids(guide, 1))
    claude.script = [[(PLAN[0], {**PLAN[1], "more": True})], ["More."]]
    ask("more of both")
    assert before <= set(ids(guide, 0)) | set(ids(guide, 1))


def test_a_spoken_no_lasts_for_the_conversation(claude, guide, ask):
    def find(**more):
        return [[("find_places", {"say_first": "Sure.", "query": "biryani", "more": False, **more})], ["Look."]]
    claude.script = [[PLAN], ["Here."]]
    ask("biryani and dessert")
    gone = guide.screen["stops"][0]["items"][0]["place"]["name"]
    claude.script = find(query="dessert", more=True, leave_out=[gone])
    ask(f"no {gone}, and more desserts")
    assert gone not in [i["place"]["name"] for i in guide.screen["stops"][0]["items"]] and guide.screen["stops"][0]["suggested"] is None
    claude.script = find()  # the AI doesn't have to say it again
    ask("just biryani then")
    assert gone not in [i["place"]["name"] for i in guide.screen["items"]]
    claude.script = find(query=gone)
    ask(f"okay, {gone} is fine")
    assert gone in [i["place"]["name"] for i in guide.screen["items"]]
