import json
import time

from guide.agent import Turn
from guide.report import report

FIND = ("find_places", {"say_first": "Let me think.", "query": "tiffin", "near": "Mylapore"})


def tool_results(request):
    return [json.loads(b["content"]) for b in request["body"]["messages"][-1]["content"]]


def show_first_two(body):
    found = json.loads(body["messages"][-1]["content"][0]["content"])["places"][:2]
    return [None, ("show", {"kind": "places", "title": "Two ideas", "items": [{"place_id": p["id"], "why": "Good"} for p in found]})]


def test_a_full_turn_searches_shows_and_speaks(claude, guide, ask):
    claude.script = [[None, FIND], show_first_two, ["Try the first one. It's lovely."]]
    turn = ask("breakfast ideas?")
    assert turn.sentences == ["Let me think.", "Try the first one.", "It's lovely."]
    assert guide.screen["kind"] == "places" and len(guide.screen["items"]) == 2
    sent = claude.requests[0]
    assert sent["headers"]["authorization"] == "Bearer sk-or-test" and "x-api-key" not in sent["headers"]
    assert sent["body"]["model"] == "anthropic/claude-haiku-5.5"


def test_an_anthropic_key_never_goes_to_openrouter(claude, memory, places, guide, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    other = type(guide)(guide.settings, memory, places, "asha")
    claude.script = [["Hi."]]
    other.hear("hi")
    other._thread.join(10)
    assert "sk-ant-secret" not in json.dumps(claude.requests)


def test_thinking_is_kept_within_a_turn_and_dropped_after(claude, guide, ask):
    claude.script = [[None, FIND], [None, "Rayar's Mess."], ["Sure."]]
    ask("breakfast?")
    assert '"thinking"' in json.dumps(claude.requests[1]["body"]["messages"])
    ask("thanks")
    assert '"thinking"' not in json.dumps(claude.requests[2]["body"]["messages"])


def test_talking_alone_leaves_the_screen_empty(claude, guide, ask):
    claude.script = [["Hello! What should I call you?"]]
    ask(None)
    assert guide.screen is None


def test_cannot_show_a_place_it_did_not_find(claude, guide, ask):
    claude.script = [[("show", {"kind": "places", "items": [{"place_id": "p5", "why": "x"}]})], ["Sorry."]]
    ask("show me")
    assert guide.screen is None and "error" in tool_results(claude.requests[1])[0]


def test_bad_tool_input_goes_back_as_an_error(claude, guide, ask):
    claude.script = [[("find_places", {"query": 5}), ("nonsense", {})], ["Okay."]]
    ask("hm")
    results = claude.requests[1]["body"]["messages"][-1]["content"]
    assert [r["is_error"] for r in results] == [True, True]


def test_memory_reaches_the_next_conversation(claude, memory, guide, ask):
    claude.script = [[("remember", {"kind": "diet", "value": "vegetarian"}),
                      ("log_visit", {"place": "Rayar's Mess", "status": "planned"})], ["Enjoy!"], ["How was it?"]]
    ask("I'm veg, going to Rayar's")
    later = type(guide)(guide.settings, memory, guide.places, "asha")
    later.hear(None)
    later._thread.join(10)
    system = claude.requests[-1]["body"]["system"]
    assert "diet: vegetarian" in system and "haven't heard back" in system and "Rayar's Mess, Mylapore" in system
    assert "You know them" in claude.requests[-1]["body"]["messages"][0]["content"]


def test_people_do_not_share_memory(memory):
    memory.remember("asha", "like", "dosa")
    assert "dosa" not in memory.summary("ravi")


def test_places_said_aloud_count_as_suggested(claude, memory, guide, ask):
    claude.script = [[FIND], lambda b: [f"Go to {json.loads(b['messages'][-1]['content'][0]['content'])['places'][0]['name']}."]]
    ask("breakfast?")
    assert len(memory.recently_suggested("asha")) == 1


def test_interrupting_keeps_the_conversation_usable(claude, guide, ask):
    claude.delay = 0.03
    claude.script = [["One two three. " * 40], ["Sure, somewhere else."]]
    first = guide.hear("ideas?")
    time.sleep(0.4)
    turn = ask("no, wait")
    assert first.cancelled and turn.sentences == ["Sure, somewhere else."]
    roles = [m["role"] for m in claude.requests[-1]["body"]["messages"]]
    assert roles == ["user", "assistant", "user"]


def test_stops_at_the_spending_limit(claude, memory, guide, ask):
    claude.usage = {"cost": 1.6}
    claude.script = [["Hi there."]]
    ask("hi")
    assert memory.spent() == 1.6
    assert "spending limit" in ask("more?").sentences[0]
    assert len(claude.requests) == 1


def test_estimates_cost_when_none_is_reported(claude, memory, ask):
    claude.script = [["Hi there."]]
    ask("hi")
    assert abs(memory.spent() - (1000 * 0.10 + 100 * 0.50) / 1e6) < 1e-9


def test_explains_failures_and_recovers(claude, guide, ask):
    claude.script = [401, 402, ["Back again."]]
    assert "key" in ask("hi").sentences[0]
    assert "credits" in ask("hi").sentences[0]
    assert ask("hi").sentences == ["Back again."]


def test_sentences_are_released_early_and_cleaned():
    turn = Turn(1)
    turn.feed("Try **Ratna Cafe**. It's 2.5 km away")
    assert turn.sentences == ["Try Ratna Cafe."]
    turn.feed(", so walk! ")
    turn.flush()
    assert turn.sentences[1] == "It's 2.5 km away, so walk!"


def test_the_download_tells_the_whole_story(claude, guide, ask):
    guide.memory.add_talk("asha", "them", "an older chat")
    claude.script = [
        [("find_places", {"say_first": "Let me think.", "query": "dosa"})],
        lambda body: [("show", {"kind": "places", "title": "Dosa", "items": [
            {"place_id": json.loads(body["messages"][-1]["content"][0]["content"])["places"][0]["id"], "why": "crisp"}]})],
        ["Go here."],
        500, 500, 500,
    ]
    ask("somewhere for dosa")
    name = guide.screen["items"][0]["place"]["name"]
    ask("and now?")
    text = report(guide.memory, "asha", guide.settings, guide.places)
    order = [text.index(x) for x in ("an older chat", "somewhere for dosa", "Searched (query: dosa)", f"{name}: crisp", "Go here.",
                                     "Problem: API error 500", "Something went wrong")]
    assert order == sorted(order)
    assert guide.settings.api_key not in text
    guide.memory.forget_everything("asha")
    assert "dosa" not in report(guide.memory, "asha", guide.settings, guide.places).lower()


def test_a_search_fills_the_list_and_marks_the_pick(claude, guide, ask):
    claude.script = [[FIND], lambda b: [f"I'd go to {tool_results({'body': b})[0]['places'][3]['name']}."]]
    ask("breakfast?")
    items = guide.screen["items"]
    assert guide.screen["kind"] == "places" and len(items) >= 4
    assert items[0]["pick"] and not any(i["pick"] for i in items[1:])


def test_style_cards_lead_to_a_search_for_them(claude, guide, ask):
    claude.script = [[("offer_styles", {"title": "What sounds good?"})], ["Tell me what looks good."], ["Sure."]]
    ask("something different")
    labels = [c["label"] for c in guide.screen["cards"]][:2]
    assert guide.tap("styles", styles=["made up"]) is None
    guide.tap("styles", styles=labels)
    guide._thread.join(10)
    assert ", ".join(labels) in claude.requests[-1]["body"]["messages"][-1]["content"]


def test_an_empty_search_always_ends_in_style_cards(claude, guide, ask):
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "ethiopian"})], ["I don't know one."]]
    ask("ethiopian?")
    assert guide.screen["kind"] == "styles"


def test_tapping_a_place_is_remembered(claude, memory, guide, ask):
    claude.script = [[FIND], ["Here you go."], ["Okay."], ["Enjoy!"]]
    ask("breakfast?")
    first, second = (i["place"] for i in guide.screen["items"][:2])
    guide.tap("no", place_id=first["id"])
    guide._thread.join(10)
    assert first not in [i["place"] for i in guide.screen["items"]]
    guide.tap("going", place_id=second["id"])
    guide._thread.join(10)
    assert {(v["name"], v["status"]) for v in memory.visits("asha")} == {(first["name"], "turned down"), (second["name"], "planned")}
    assert first["name"] not in [p["name"] for p in guide.places.find("asha", limit=200)["places"]]
    assert guide.tap("going", place_id="p99999") is None


def listed(guide):
    return {i["place"]["name"] for i in guide.screen["items"]}


def test_more_brings_only_new_places(claude, guide, ask):
    find = ("find_places", {"say_first": "Hm.", "query": "burgers"})
    claude.script = [[find], ["Here."], [find], ["More."], [find], ["Same again."]]
    ask("burgers please")
    first = listed(guide)
    ask("any other options?")  # the AI forgot to set `more`
    second = listed(guide)
    assert not first & second
    ask("show me the burgers again")
    assert first & listed(guide)


def test_looks_closer_at_a_place(claude, guide, ask):
    def check(body):
        ids = [p["id"] for p in json.loads(body["messages"][-1]["content"][0]["content"])["places"][:2]]
        return [("check_place", {"say_first": "Let me see.", "place_ids": ids, "question": "parking"})]
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "cafe"})], check, ["Can't tell."]]
    ask("a cafe with parking?")
    assert len(tool_results(claude.requests[2])[0]["places"]) == 2
    claude.script = [[("check_place", {"say_first": "Hm.", "place_ids": ["p9999"], "question": "x"})], ["No."]]
    ask("and that one?")
    assert "error" in tool_results(claude.requests[-1])[0]


def web_reply(monkeypatch, content="Cafe X opened in Adyar.", fail=False):
    import requests
    sent = []

    class Reply:
        status_code = 402

        def raise_for_status(self):
            if fail:
                raise requests.HTTPError("no", response=self)

        def json(self):
            return {"choices": [{"message": {"content": content, "annotations": [
                {"type": "url_citation", "url_citation": {"url": "https://www.example.com/a"}}]}}], "usage": {"cost": 0.0075}}

    monkeypatch.setattr(requests, "post", lambda url, **k: sent.append((url, k)) or Reply())
    return sent


WEB = ("search_web", {"say_first": "Let me look.", "question": "What cafes opened lately in Adyar?"})


def test_web_search_is_counted_and_used_once_a_turn(claude, guide, memory, ask, monkeypatch):
    sent = web_reply(monkeypatch)
    claude.script = [[WEB], [WEB], ["Cafe X, says one site."]]
    before = memory.spent()
    ask("what's new?")
    assert tool_results(claude.requests[1])[0]["sites"] == ["example.com"]
    assert "error" in tool_results(claude.requests[2])[0] and len(sent) == 1
    assert memory.spent() - before > 0.0075 and sent[0][0].endswith("/v1/chat/completions")
    assert "Searched the web" in report(memory, "asha", guide.settings, guide.places)


def test_a_failed_web_search_is_admitted(claude, guide, ask, monkeypatch):
    web_reply(monkeypatch, fail=True)
    claude.script = [[WEB], ["I couldn't look that up."]]
    assert ask("what's new?").sentences[-1] == "I couldn't look that up."
    assert "402" in tool_results(claude.requests[1])[0]["error"]


def test_reviews_are_not_saved_in_the_record(claude, guide, memory, ask, monkeypatch):
    monkeypatch.setattr(guide.places, "check", lambda p, q: {"name": p["name"], "reviews": ["SECRET WORDS (5 stars, today)"]})

    def check(body):
        return [("check_place", {"say_first": "Hm.", "place_ids": [json.loads(body["messages"][-1]["content"][0]["content"])["places"][0]["id"]], "question": "x"})]
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "cafe"})], check, ["Fine."]]
    ask("tell me about a cafe")
    assert "SECRET" in json.dumps(claude.requests[2]["body"]) and "SECRET" not in json.dumps(memory.events("asha"))
    assert "1 reviews read" in report(memory, "asha", guide.settings, guide.places)


def test_an_empty_web_answer_falls_back_to_the_pages(claude, guide, ask, monkeypatch):
    web_reply(monkeypatch, content=None)
    claude.script = [[WEB], ["I couldn't find out."]]
    ask("what's new?")
    assert "empty" in tool_results(claude.requests[1])[0]["error"]  # the pages had no text either

    import requests

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "", "annotations": [{"type": "url_citation", "url_citation": {
                "url": "https://www.example.com/a", "title": "Food fair", "content": "At Island Grounds\nuntil Sunday"}}]}}]}

    monkeypatch.setattr(requests, "post", lambda url, **k: Reply())
    claude.script = [[WEB], ["There's a fair."]]
    ask("and now?")
    assert "At Island Grounds until Sunday" in tool_results(claude.requests[-1])[0]["notes"]


def test_it_is_told_when_no_reviews_came(claude, guide, ask):
    def check(body):
        return [("check_place", {"say_first": "Hm.", "place_ids": [json.loads(body["messages"][-1]["content"][0]["content"])["places"][0]["id"]], "question": "kids"})]
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "cafe"})], check, ["Not sure."]]
    ask("a cafe good for kids?")
    assert "No reviews came through" in tool_results(claude.requests[2])[0]["note"]


def test_only_more_of_the_same_is_not_a_surprise(claude, guide, ask, monkeypatch):
    used, find = [], guide.places.find
    monkeypatch.setattr(guide.places, "find", lambda *a, **k: used.append(k["adventure"]) or find(*a, **k))
    search = [("find_places", {"say_first": "Hm.", "query": "burgers", "adventure": "surprise"})]
    claude.script = [search, ["One."], search, ["Two."], search, ["Three."]]
    for say in ("any others?", "something different", "surprise me"):
        ask(say)
    assert used == ["mix", "surprise", "surprise"]


def test_asking_for_new_places_looks_up_the_webs_names(claude, guide, ask, monkeypatch):
    sent = web_reply(monkeypatch, content="Names: Double Roti; Nowhere\n\nBoth opened in December.")
    claude.script = [[("find_places", {"say_first": "Hm.", "query": "cafe", "google_search": "new cafes for brunch", "newly_opened": True})], ["Try it."]]
    ask("any newly opened cafes?")
    first = tool_results(claude.requests[1])[0]
    assert "December" in first["web"]["notes"] and first["not_found"] == ["Nowhere"] and len(sent) == 1
    assert first["places"][0]["name"] == "Double Roti" and "web" in first["places"][0]["newness"]
    assert first["google_phrase"] == "new cafes"
    assert [i["place"]["name"] for i in guide.screen["items"]] == ["Double Roti"]


def test_the_clock_does_not_change_the_search(claude, guide, ask, monkeypatch):
    used, find = [], guide.places.find
    monkeypatch.setattr(guide.places, "find", lambda *a, **k: used.append(k["google_search"]) or find(*a, **k))

    def search(words):
        return [("find_places", {"say_first": "Hm.", "query": "cafe", "google_search": words})]
    claude.script = [search("newly opened cafes good for breakfast or brunch"), ["A."], search("healthy light breakfast cafe"), ["B."],
                     search("quiet breakfast cafes"), ["C."]]
    for say in ("cafes", "something healthy", "for breakfast tomorrow"):
        ask(say)
    assert used == ["newly opened cafes", "healthy light cafe", "quiet breakfast cafes"]
