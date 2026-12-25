import json

import pytest

from guide import mixer
from guide.inside import USED, memory_now
from guide.memory import KINDS
from guide.places import Places


def steps(turn, tool=None):
    rows = turn.trace.snapshot()["steps"]
    return [s for s in rows if s.get("tool") == tool] if tool else rows


def test_every_step_of_a_reply_is_recorded_in_order(claude, ask):
    claude.script = [[("find_places", {"say_first": "Let me look.", "query": "burgers", "near": "T Nagar"})], ["Try the first one."]]
    turn = ask("burgers")
    now = turn.trace.snapshot()
    assert [s["kind"] for s in now["steps"]] == ["heard", "recall", "think", "tool", "think", "noted"]
    assert now["done"] and now["cost"] == turn.cost > 0
    assert all(s["state"] == "done" and s["start"] <= s["end"] <= now["seconds"] for s in now["steps"])
    think = now["steps"][2]
    assert think["tools"][0]["input"]["query"] == "burgers" and think["tokens"]["written"] == 100
    assert json.dumps(now)


def test_the_search_numbers_add_up(claude, ask, memory):
    memory.remember("asha", "dislike", "american")
    memory.log_visit("asha", {"key": "x", "name": "Murugan Idli Shop"}, "visited")
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "", "vegetarian": True, "max_price_each": 400})], ["There."]]
    s = steps(ask("anything veg under 400"), "find_places")[0]
    assert s["checked"] - sum(n for _, n in s["dropped"]) == s["kept"] == len(s["picks"])
    why = dict(s["dropped"])
    assert why["You've been there"] >= 1 and why["Over the budget"] and why["No vegetarian food"]
    assert ["Budget", "Up to ₹400 each"] in s["filters"] and ["Diet", "Vegetarian"] in s["filters"]
    assert any("american" in what for what, _ in s["memory_used"])
    for p in s["picks"]:
        assert sum(n for _, n in p["parts"]) == pytest.approx(p["points"], abs=0.06)


def test_the_points_shown_are_the_ones_used_to_rank(places, monkeypatch):
    seen, told = [], {}
    real = mixer.mix
    monkeypatch.setattr(mixer, "mix", lambda found, *a: seen.extend(found) or real(found, *a))
    places.find("asha", "biryani", near="Adyar", tell=lambda **k: told.update(k))
    used = {f["place"]["name"]: round(f["score"], 2) for f in seen}
    assert told["picks"] and all(used[p["name"]] == p["points"] for p in told["picks"])


def test_google_searches_show_the_exact_words_and_failures(memory, monkeypatch):
    from guide.config import ROOT
    import requests

    places, told = Places(ROOT / "data" / "chennai.json", memory, "key"), {}

    def post(url, json, **kw):
        assert json["textQuery"] == "vegetarian cosy cafes in Adyar, Chennai"
        raise requests.ConnectionError("https://secret")

    monkeypatch.setattr(requests, "post", post)
    places.find("asha", "cafe", google_search="cosy cafes", near="Adyar", vegetarian=True, tell=lambda **k: told.update(k))
    assert told["google"] == [{"phrase": "vegetarian cosy cafes in Adyar, Chennai", "why": "what was asked", "state": "failed", "seconds": 0.0}]


def test_thinking_is_only_asked_for_while_the_panel_is_open(claude, ask, guide):
    claude.script = [["Hello."], ["Hi."], 400, ["Still here."], ["And again."]]
    ask("hi")
    assert "thinking" not in claude.requests[-1]["body"]
    guide.show_thoughts = True
    ask("hello")
    assert claude.requests[-1]["body"]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert ask("still there?").sentences == ["Still here."]  # refused, so it asked again without it
    ask("ok")
    assert "thinking" not in claude.requests[-1]["body"]


def test_problems_and_refused_tools_show_up(claude, ask):
    claude.script = [[("find_places", {"query": 5})], [("remember", {"kind": "like", "value": "dosa"})], 500, 500, 500]
    turn = ask("hi")
    assert steps(turn, "find_places")[0]["result"]["error"]
    assert steps(turn)[-1]["kind"] == "problem" and turn.trace.snapshot()["done"]
    assert "failed" in [s["state"] for s in steps(turn)]


def test_memory_keeps_a_log_of_every_change(claude, ask, guide, memory):
    claude.script = [[("remember", {"kind": "diet", "value": "non-veg"})], ["Noted."], [("remember", {"kind": "diet", "value": "vegetarian"})], ["Noted."]]
    ask("I eat everything")
    turn = ask("I've turned vegetarian")
    new = memory.changes("asha")[0]
    assert (new["did"], new["was"], new["value"], new["by"], new["why"]) == ("changed", "non-veg", "vegetarian", "guide", "I've turned vegetarian")
    assert steps(turn, "remember")[0]["change"]["did"] == "changed"
    now = memory_now(guide, "Asia/Kolkata")
    assert now["facts"][0]["used"] == "Every search drops places without vegetarian food." and len(now["changes"]) == 2
    assert json.dumps(now)


def test_forgotten_words_leave_the_log_too(memory):
    memory.remember("asha", "budget", "300", why="I only have 300")
    old = memory.remember("asha", "budget", "500", why="ok, 500")
    memory.remember("asha", "like", "dosa", why="I love dosa")
    memory.remember("asha", "like", "Dosa")
    assert memory.changes("asha")[0]["did"] == "kept"
    assert memory.forget_fact("asha", old) and not memory.forget_fact("asha", old)
    log = [{k: v for k, v in c.items() if k != "at"} for c in memory.changes("asha")]  # a time can have 500 in it too
    assert log[0]["did"] == "forgot" and "300" not in str([c for c in log if c["kind"] == "budget"]) and "500" not in str(log)
    assert "I love dosa" in str(log)
    memory.log_visit("asha", {"key": "k", "name": "Quiet Beans"}, "planned", by="you", why="Tapped")
    memory.log_visit("asha", {"key": "k", "name": "Quiet Beans"}, "visited", 4, "calm")
    assert (memory.changes("asha")[0]["did"], memory.changes("asha")[0]["was"]) == ("changed", "planned")
    assert memory.forget_visit("asha", memory.visits("asha")[0]["id"]) and "Quiet Beans" not in str(memory.changes("asha"))
    memory.forget_everything("asha")
    assert memory.changes("asha") == []


def test_every_kind_of_memory_says_what_it_is_used_for():
    assert set(KINDS) | {"planned", "visited", "skipped", "turned down"} == set(USED)
