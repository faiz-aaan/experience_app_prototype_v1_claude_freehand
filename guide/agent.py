"""The guide's brain: one conversation with Claude, and the tools it can use."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter, deque
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic
import requests

from . import plan, prompt, web
from .config import Settings
from .memory import KINDS, Memory, norm
from .mixer import ADVENTURE
from .places import Places, goes_by, km, words
from .styles import LABELS
from .trace import Trace

log = logging.getLogger(__name__)

MAX_STEPS = 6
OWN = ("vegetarian", "non_vegetarian", "max_price_each", "newly_opened", "include_visited")  # what one stop of a plan can set for itself
MORE = re.compile(r"\b(more|others?|another|else|different|new(ly)?|hidden)\b", re.I)
OPEN = re.compile(r"\b(surpris\w*|different|unusual|hidden|unexpected|adventur\w*|something (else|new))\b", re.I)
_when = r"(?:breakfast|brunch|lunch|dinner|morning|afternoon|evening|night|tonight|christmas)"
WHEN = re.compile(rf"(?:\b(?:good|open|perfect|great|ideal)?\s*\bfor\s+)?(?:\ba\s+)?(?:\b(?:relaxed|slow|quick|early|late)\s+)?\b{_when}\b(?:\s*(?:,|or|and)\s*{_when}\b)*", re.I)
MAX_HISTORY_CHARS = 120_000  # past this, start afresh from memory to keep requests cheap

_text = {"type": "string"}


def _tool(name, description, properties, required):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": properties, "required": required,
                             "additionalProperties": False}}


TOOLS = [
    _tool("find_places",
          "Search real food places in the city. It already leaves out places this person has been to, breaks their "
          "diet rule, or offers a cuisine they dislike, and it mixes places near their taste with new ones. The results "
          "appear on their screen as a list with pictures, for them to choose from. If they name two areas, call it once for each.",
          {
              "say_first": {**_text, "description": "A few natural words to say aloud while you look, such as "
                            "'Hmm, let me think of somewhere near Adyar.' Vary it."},
              "query": {**_text, "description": "Only food words: a dish, cuisine or type of place, such as 'biryani', "
                        "'spicy' or 'korean'. Leave moods and occasions out. Several words find places that fit any of "
                        "them. Empty means anything."},
              "google_search": {**_text, "description": "The same wish as you would type it into Google Maps, such as "
                                "'authentic non-veg Punjabi restaurants' or 'quiet cafes good for working'. Moods and "
                                "occasions belong here. Leave out the area, the city and anything private about them. Add breakfast, "
                                "lunch, a time of day or a holiday only if they said it."},
              "twist_search": {**_text, "description": "A second Google Maps phrase that keeps what they need but fuses their "
                               "taste with something new, such as 'Japanese cafes good for working' for someone who likes "
                               "continental. Take the idea from the sparks in <now>. Fill it in whenever they're open to "
                               "ideas or ask for more."},
              "adventure": {"type": "string", "enum": list(ADVENTURE), "description": "safe: just what they asked for. mix: the "
                            "usual. surprise: they want something different, hidden or unexpected. "
                            "Just asking for more is mix."},
              "more": {"type": "boolean", "description": "True when they want more, other or different places. Leaves out every "
                       "place already shown in this conversation."},
              "leave_out": {"type": "array", "items": _text, "description": "Places or chains they said no to, by their short name, such as 'Pizza Hut'. "
                            "They stay out for the rest of the conversation."},
              "title": {**_text, "description": "A heading for the list, two to four words, such as 'Burgers in Chennai'."},
              "near": {**_text, "description": "An area or a place name, or 'me' for where they are now. Leave out if unknown, or if they say distance doesn't matter."},
              "max_km": {"type": "number", "description": "How far they'd go from there. Defaults to 6."},
              "vegetarian": {"type": "boolean", "description": "True if anyone eating needs vegetarian food."},
              "non_vegetarian": {"type": "boolean", "description": "True if they asked for non-veg. Leaves out pure veg places."},
              "max_price_each": {"type": "number", "description": "The most each person wants to pay, in rupees."},
              "newly_opened": {"type": "boolean", "description": "True if they want places that opened lately or are about to. "
                               "This searches the web too, and gives you its notes."},
              "names": {"type": "array", "items": _text, "description": "Up to six exact place names to look up in one go, such as "
                        "those in web notes. Only these come back."},
              "include_visited": {"type": "boolean", "description": "True only if they want to go back somewhere."},
          }, ["say_first", "query"]),
    _tool("plan_stops",
          "Plan anything that takes more than one place, with two to eight stops. It fits whenever one place wouldn't do: different foods "
          "or drinks, different meals or days, different areas, people with different needs, or the same food at several places "
          "for a crawl. They may only list things, such as 'momos and a good coffee', and never say 'plan'. It searches for every stop "
          "at the same time, and puts all the stops on their screen, so they can choose a place for each. When one place is enough, as "
          "for one meal with several dishes, a choice such as 'dosa or pizza', or a list to compare, use find_places. Each stop can have "
          "its own area, diet and budget. To change a plan, call it again with every stop, in order.",
          {
              "say_first": {**_text, "description": "A few natural words to say aloud while you look."},
              "leave_out": {"type": "array", "items": _text, "description": "Places or chains they said no to, by their short name, such as 'Pizza Hut'. "
                            "They stay out for the rest of the conversation."},
              "title": {**_text, "description": "A heading, two to five words, such as 'A lazy Sunday'."},
              "stops": {"type": "array", "description": "In the order they'd go.", "items": {
                  "type": "object", "additionalProperties": False, "required": ["what"], "properties": {
                      "what": {**_text, "description": "What this stop is for, one to three words, such as 'Breakfast' or 'Momos'."},
                      "query": {**_text, "description": "Only food words, as in find_places."},
                      "google_search": {**_text, "description": "The wish for this stop as you would type it into Google Maps, without the area or city. Add no cuisine they didn't ask for."},
                      "near": {**_text, "description": "Only if this stop has its own area. A place id works too."},
                      "place_id": {**_text, "description": "A place they've settled on for this stop. It isn't searched again."},
                      "keep": {"type": "boolean", "description": "True to leave this stop as it is on the screen, while you change another."},
                      **{k: {"type": kind, "description": f"Only for this stop. {says}"} for k, kind, says in (
                          ("vegetarian", "boolean", "Someone needs vegetarian food here."), ("non_vegetarian", "boolean", "They want non-veg here."),
                          ("max_price_each", "number", "In rupees, only if they gave a budget."), ("max_km", "number", "From its own area."),
                          ("newly_opened", "boolean", "They want a place that opened lately."),
                          ("include_visited", "boolean", "They want to go back to a place they know."))}}}},
              "near": {**_text, "description": "One area for the whole plan, or 'me' for where they are now. Leave out if unknown."},
              "max_km": {"type": "number", "description": "How far they'd go from there."},
              "vegetarian": {"type": "boolean", "description": "True if every stop needs vegetarian food."},
              "non_vegetarian": {"type": "boolean"},
              "max_price_each": {"type": "number", "description": "The most each person wants to pay at any stop, in rupees. Only if they gave a budget."},
              "more": {"type": "boolean", "description": "True when they want other places than those already shown."},
          }, ["say_first", "stops"]),
    _tool("update_plan",
          "Choose places for the stops of the plan on the screen, once they've told you which they want. Never right after plan_stops. Set go to true once they agree "
          "to the whole plan: it's then saved, and the route is shown.",
          {
              "picks": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False, "required": ["stop", "place_id"],
                  "properties": {"stop": {"type": "integer", "description": "1 for the first stop."}, "place_id": _text}}},
              "go": {"type": "boolean"},
              "open": {"type": "integer", "description": "A stop to open on their screen, 1 for the first, when they ask where its options are. Then leave picks empty."},
          }, ["picks"]),
    _tool("check_place",
          "Look closer at places you already found, to answer any question about them or to compare them. Gives their "
          "details and dated reviews from Google. You read those and work out the answer.",
          {
              "say_first": {**_text, "description": "A few natural words to say while you look, such as 'Let me see what people say.'"},
              "place_ids": {"type": "array", "items": _text, "description": "One to four ids from find_places."},
              "question": {**_text, "description": "What they want to know, in the few plain words a reviewer would use."},
          }, ["say_first", "place_ids", "question"]),
    _tool("search_web",
          "Search the open web. It is slower and costs a little, so use it only for what the other tools can't tell you: what has "
          "newly opened, food events, what people are talking about, or a detail reviewers didn't mention that matters.",
          {
              "say_first": {**_text, "description": "A few natural words to say while you look."},
              "question": {**_text, "description": "A full question with the area or place name. Nothing private about the person."},
          }, ["say_first", "question"]),
    _tool("offer_styles",
          "Put picture cards of kinds of food on the screen, so they can tap the ones they fancy. Every card has real "
          "places behind it. Use it when you can't suggest well: they want something different but can't say what, a search "
          "found little, or they've turned down what you offered.",
          {
              "title": {**_text, "description": "A short question, such as 'What sounds good?'"},
              "near": {**_text, "description": "Only if they must stay near a place."},
              "max_km": {"type": "number"},
              "vegetarian": {"type": "boolean"},
              "non_vegetarian": {"type": "boolean"},
          }, ["title"]),
    _tool("show",
          "Put something else on the screen, replacing what is there. Use it sparingly.",
          {
              "kind": {"type": "string", "enum": ["places", "route", "map", "note", "clear"],
                       "description": "places: a shorter list than the search gave. route: stops in order. map: where places are. "
                                      "note: a few short lines worth reading, such as what to order. clear: empty the screen."},
              "title": {**_text, "description": "A short title."},
              "items": {"type": "array", "description": "For places, route and map.", "items": {
                  "type": "object", "additionalProperties": False, "required": ["place_id", "why"],
                  "properties": {"place_id": _text, "why": {**_text, "description": "Under 12 words: why, or what to have there."}}}},
              "lines": {"type": "array", "items": _text, "description": "For note."},
          }, ["kind"]),
    _tool("remember", "Save one lasting fact about this person.",
          {"kind": {"type": "string", "enum": KINDS}, "value": {**_text, "description": "One thing only, one to three words, such as "
                    "'non-veg', 'continental' or 'filter coffee'. Save a like and a dislike as two facts."}},
          ["kind", "value"]),
    _tool("forget", "Delete a saved fact that is wrong or that they want removed.",
          {"fact_id": {"type": "integer", "description": "The number in brackets beside the fact."}}, ["fact_id"]),
    _tool("log_visit", "Record that they plan to go to a place, went, or didn't go in the end.",
          {
              "place": {**_text, "description": "The place id, or its name if it didn't come from a search."},
              "status": {"type": "string", "enum": ["planned", "visited", "skipped"]},
              "rating": {"type": "integer", "description": "1 to 5, only if their words make it clear."},
              "note": {**_text, "description": "What they said about it, in a few words."},
          }, ["place", "status"]),
]
_SCHEMAS = {t["name"]: t["input_schema"] for t in TOOLS}
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def check(value, schema, where="input") -> str | None:
    """Return what is wrong with a tool input, or None."""
    kind = schema.get("type")
    if not isinstance(value, _TYPES[kind]) or (kind in ("integer", "number") and isinstance(value, bool)):
        return f"{where} must be a {kind}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} must be one of {schema['enum']}"
    if kind == "object":
        missing = [k for k in schema.get("required", []) if k not in value]
        if missing:
            return f"{where} is missing {missing}"
        for k, v in value.items():
            if k not in schema["properties"]:
                return f"{where} has an unknown field {k}"
            if problem := check(v, schema["properties"][k], k):
                return problem
    if kind == "array":
        for v in value:
            if problem := check(v, schema["items"], where):
                return problem
    return None


def _for_record(result: dict) -> dict:
    """Leave Google's reviews out of the saved record: they aren't ours to keep. Say only how many there were."""
    if "stops" in result:
        return {**result, "stops": [_for_record(s) for s in result["stops"]]}
    if "places" not in result:
        return result
    kept = []
    for p in result["places"]:
        about = p.get("reviews")
        kept.append({k: v for k, v in p.items() if k not in ("reviewers_say", "reviews", "google_summary")}
                    | ({"reviews_used": len(about) if isinstance(about, list) else 0} if about else {}))
    return {**result, "places": kept}


def speakable(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


class Turn:
    """One reply in progress. The page reads it while the agent thread writes it."""

    def __init__(self, number: int):
        self.number = number
        self.trace = Trace(number)
        self.sentences: list[str] = []
        self.done = False
        self.cancelled = False
        self.listed = False  # a search in this turn already put a list on the screen
        self.planned = False  # this turn put a plan with several stops on the screen
        self.stuck = False  # the last search found nothing
        self.open_to_anything = True  # False when they only asked for more of the same
        self.wants_more = False  # they asked for something other than what they've seen
        self.seen: frozenset[str] = frozenset()  # places shown before this turn
        self.searched_web = False
        self.mentions_time = True  # they've spoken of a meal or a time of day in this conversation
        self.cost = 0.0
        self._buffer = ""
        self._began = time.monotonic()
        self.first_words: float | None = None  # seconds until there was something to say

    @property
    def seconds(self) -> float:
        return round(time.monotonic() - self._began, 1)

    def feed(self, text: str) -> None:
        """Take streamed text and release whole sentences, so speech can start early."""
        self._buffer += text
        while m := re.search(r"[.!?…।](?=[\s\"”’])[\"”’]?\s*|\n+", self._buffer):
            self._release(self._buffer[: m.end()])
            self._buffer = self._buffer[m.end():]

    def flush(self) -> None:
        self._release(self._buffer)
        self._buffer = ""

    def say(self, text: str) -> None:
        self.flush()
        self._release(text)

    def _release(self, text: str) -> None:
        if text := speakable(text):
            if self.first_words is None:
                self.first_words = self.seconds
            self.sentences.append(text)


class Guide:
    def __init__(self, settings: Settings, memory: Memory, places: Places, person: str):
        self.settings, self.memory, self.places, self.person = settings, memory, places, person
        self.here: tuple[float, float] | None = None
        self.language = "English"
        self.screen: dict | None = None
        self.turn: Turn | None = None
        self.messages: list[dict] = []
        self.system = ""
        self._shown: set[str] = set()  # names of every place that has been on the screen
        self._no: set[str] = set()  # places and chains they said no to in this conversation
        self._found: set[str] = set()  # ids that searches returned in this conversation
        self._thread: threading.Thread | None = None
        self._count = 0
        self._sparks: list[str] = []  # cuisines offered to the AI as ideas for a twist
        self._said = ""  # what they've said lately
        self._last = ""  # the very last thing they said, kept beside anything saved because of it
        self.traces: deque[Trace] = deque(maxlen=8)  # how the last replies came about, for the "How it thinks" panel
        self.show_thoughts = False  # ask for a summary of its thinking. The page turns this on while the panel is open.
        self._thoughts_refused = False
        if settings.provider == "openrouter":
            # OpenRouter speaks the Anthropic Messages API and takes its key as a bearer token.
            self.client = anthropic.Anthropic(
                base_url=settings.base_url, auth_token=settings.api_key, timeout=45)
        else:
            self.client = anthropic.Anthropic(base_url=settings.base_url, api_key=settings.api_key, timeout=45)

    # Called by the page
    def hear(self, text: str | None, **how) -> Turn:
        """Start answering. None means they just opened the app. `how` is only for the record."""
        self.stop()
        self._note("said" if text else "opened", text=text, language=self.language, **how)
        self._count += 1
        self.turn = turn = Turn(self._count)
        self.traces.append(turn.trace)
        self._last = text or ""
        turn.seen = frozenset(self._shown)
        turn.wants_more = bool(text and how.get("how") != "tapped" and MORE.search(text))
        self._said = f"{self._said} {text or ''}"[-4000:]
        turn.mentions_time = bool(re.search(_when, self._said, re.I)) or not self._said.isascii()  # other languages have their own words
        turn.open_to_anything = not turn.wants_more or bool(OPEN.search(text))
        with turn.trace.step("heard", text=text or "", how=how.get("how", "typed") if text else "opened", sure=how.get("sure"),
                             listened=how.get("listened"), language=self.language):
            pass
        self._thread = threading.Thread(target=self._answer, args=(turn, text), daemon=True)
        self._thread.start()
        return turn

    def tap(self, action: str, **what) -> Turn | None:
        """They chose something on the screen. This counts as them speaking."""
        if action == "styles":
            picked = [s for s in what.get("styles", []) if s in LABELS]
            if not picked:
                return None
            return self.hear(f"I'd like: {', '.join(picked)}. (Picked on the style cards. Search for all of these together, "
                             "with exactly these words as the query.)", how="tapped")
        if action == "other_styles":
            return self.hear("(Tapped 'Show me other styles' under the list.)", how="tapped")
        if action in ("picks", "plan"):
            self._pick({int(i): p for i, p in what.get("picks", {}).items()})
            if action == "picks":  # they're still choosing, so there's nothing to say yet
                return None
            going = self._settle(by="you", why="Tapped to go with the plan")
            return going and self.hear(f"I'll go with this plan: {going}. (Tapped on the screen. Every place came from your own searches. It's all "
                                       "saved as planned and the route is on the screen, so no tool is needed. Just answer.)", how="tapped")
        if action == "closer" and (stop := self._stop(what.get("stop"))) and (place := self.places.by_id.get(what.get("place_id"))):
            return self.hear(f"Find {stop['what'].lower()} closer to {place['name']}. (Tapped on the screen. Use plan_stops: only "
                             f"{stop['what']} changes, with near set to {place['id']}. Keep the other stops.)", how="tapped")
        place = self.places.by_id.get(what.get("place_id"))
        if place is None or place["id"] not in self._found:
            return None
        if action == "going":
            self.memory.log_visit(self.person, place, "planned", by="you", why="Tapped 'I'll go here'")
            return self.hear(f"I'll go to {place['name']}. (Tapped on the screen, and already saved as planned.)", how="tapped")
        if action == "no":
            self.memory.log_visit(self.person, place, "turned down", by="you", why="Tapped 'Not for me'")
            if self.screen and "items" in self.screen:
                left = [i for i in self.screen["items"] if i["place"] is not place]
                self.screen = {**self.screen, "items": left} if left else None
            elif self.screen and "stops" in self.screen:
                self._replace_stops([{**s, "items": [i for i in s["items"] if i["place"] is not place],
                                      **{k: None for k in ("chosen", "suggested") if s[k] == place["id"]}} for s in self.screen["stops"]])
            return self.hear(f"Not {place['name']}. (Tapped 'Not for me'. It's saved and off the list. The rest of the list "
                             "is still there.)", how="tapped")
        return None

    def stop(self) -> None:
        if self.turn and not self.turn.done:
            self.turn.cancelled = True
            if self._thread:
                self._thread.join(timeout=2)

    # The agent thread
    def _answer(self, turn: Turn, text: str | None) -> None:
        added: list[dict] = []
        try:
            if self.memory.spent() >= self.settings.spend_limit:
                with turn.trace.step("problem", what=f"The ${self.settings.spend_limit:g} spending limit is reached, so the AI wasn't asked."):
                    pass
                turn.say("I've reached the spending limit you set for me, so I have to stop here. "
                         "You can raise it in the dot env file.")
                return
            with turn.trace.step("recall") as step:
                if fresh := not self.messages or len(json.dumps(self.messages, default=str)) > MAX_HISTORY_CHARS:
                    self.messages, self._found, self._no = [], set(), set()
                    self.system = prompt.SYSTEM.format(
                        city=self.places.city["city"], memory=self.memory.summary(self.person))
                situation = self._situation()
                added.append({"role": "user", "content": situation + (text or self._opening())})
                step.set(fresh=fresh, remembered=self.memory.summary(self.person, talk=fresh), situation=re.sub(r"</?now>", "", situation).strip(),
                         facts=len(self.memory.facts(self.person)), visits=len(self.memory.visits(self.person)), earlier=len(self.messages))
            self._loop(turn, added)
            if turn.stuck and not turn.cancelled:  # never leave them with nothing to go on
                self._run(turn, "offer_styles", {"title": "What sounds good instead?"})
        except anthropic.AuthenticationError as e:
            self._note("problem", what=f"API error {e.status_code}")
            turn.say("My key isn't being accepted. Could you check the one in the dot env file?")
        except anthropic.PermissionDeniedError as e:
            self._note("problem", what=f"API error {e.status_code}")
            turn.say("Your key isn't allowed to use this model. Check the account's settings.")
        except anthropic.RateLimitError as e:
            self._note("problem", what=f"API error {e.status_code}")
            turn.say("I'm getting too many requests right now. Give me a minute and ask again.")
        except anthropic.APIStatusError as e:
            log.error("API error %s: %s", e.status_code, e.message)
            self._note("problem", what=f"API error {e.status_code}: {e.message}")
            turn.say("Your AI account is out of credits." if e.status_code == 402
                     else "Something went wrong on my side. Could you say that again?")
        except anthropic.APIConnectionError:
            self._note("problem", what="No connection to the AI")
            turn.say("I can't reach the internet right now. Check your connection and try again.")
        except Exception as e:
            log.exception("The guide failed to answer")
            self._note("problem", what=f"{type(e).__name__}: {e}")
            turn.say("Sorry, I lost my train of thought. Could you say that again?")
        else:
            self._commit(turn, added, text)
        finally:
            turn.flush()
            self._note("reply", text=" ".join(turn.sentences), first_words=turn.first_words, seconds=turn.seconds,
                       cost=turn.cost, stopped_early=turn.cancelled)
            turn.trace.finish(cost=turn.cost, first_words=turn.first_words, stopped=turn.cancelled, said=" ".join(turn.sentences))
            turn.done = True

    def _note(self, kind: str, **body) -> None:
        """Keep a record for the download. Losing one must never spoil the conversation."""
        if kind == "problem" and self.turn:
            with self.turn.trace.step("problem", **body):
                pass
        try:
            self.memory.add_event(self.person, kind, **body)
        except Exception:
            log.exception("Could not record what happened")

    def _commit(self, turn: Turn, added: list[dict], text: str | None) -> None:
        if turn is not self.turn:  # a newer turn has already taken over
            return
        turn.flush()
        said = " ".join(turn.sentences)
        if turn.cancelled:
            # The reply was cut off, so keep only a plain record of it.
            added = [added[0], {"role": "assistant", "content": f"{said} (They interrupted you here.)"}]
        # Thinking is only needed inside a turn. Without it, the history stays valid
        # whichever provider answers next.
        for m in added:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                m["content"] = [b for b in m["content"] if b["type"] not in ("thinking", "redacted_thinking")]
        self.messages += [m for m in added if m["content"]]
        with turn.trace.step("noted") as step:
            if text:
                self.memory.add_talk(self.person, "them", text)
            if said:
                self.memory.add_talk(self.person, "you", said)
                spoken = f" {norm(said)} "
                self._mark_picks(turn, spoken)
                named = [p for p in (self.places.by_id[i] for i in self._found) if f" {norm(p['name'])} " in spoken]
                self.memory.note_suggested(self.person, named)
                step.set(suggested=[p["name"] for p in named])
            step.set(lines=bool(text) + bool(said))

    def _mark_picks(self, turn: Turn, spoken: str) -> None:
        """Move the places it just recommended aloud to the top of the list. In a plan, mark them in their stops."""
        if turn.planned and self.screen and self.screen["kind"] == "plan":
            for s in self.screen["stops"]:
                named = [i["place"]["id"] for i in s["items"] if f" {norm(i['place']['name'])} " in spoken]
                if len(named) == 1:
                    s["suggested"] = named[0]
            return
        if not turn.listed or not self.screen or self.screen["kind"] != "places":
            return
        items = [{**i, "pick": f" {norm(i['place']['name'])} " in spoken} for i in self.screen["items"]]
        if sum(i["pick"] for i in items) <= 3:
            self.screen = {**self.screen, "items": sorted(items, key=lambda i: not i["pick"])}

    def _opening(self) -> str:
        known = self.memory.facts(self.person) or self.memory.visits(self.person)
        return prompt.START.format(extra=prompt.KNOWN if known else prompt.NEW)

    def _situation(self) -> str:
        t = datetime.now(ZoneInfo(self.places.city["timezone"]))
        where = f"near {self.places.nearest_area(self.here)}" if self.here else "not shared"
        on_screen = self.screen["title"] or self.screen["kind"] if self.screen else "nothing"
        if self.screen and self.screen["kind"] == "plan":
            on_screen += ", a plan. " + "; ".join(
                f"Stop {n}, {s['what']}: " + (f"they chose {p['name']} ({p['id']})" if (p := self.places.by_id.get(s["chosen"])) else f"not chosen yet, {len(s['items'])} places on offer")
                for n, s in enumerate(self.screen["stops"], 1))
        self._sparks = self.places.sparks(self.person)
        return (f"<now>{t:%A %d %B %Y, %I:%M %p}. Their location: {where}. On the screen: {on_screen}. "
                f"They are speaking {self.language}. Sparks for a twist: {', '.join(self._sparks)}.</now>\n")

    def _loop(self, turn: Turn, added: list[dict]) -> None:
        for step in range(MAX_STEPS):
            reply = self._ask(turn, added, last=step == MAX_STEPS - 1)
            if reply is None:  # interrupted
                return
            calls = [b for b in reply.content if b.type == "tool_use"]
            if reply.stop_reason == "refusal":
                turn.say("I can't help with that one. Shall we get back to food?")
                added[:] = [added[0], {"role": "assistant", "content": " ".join(turn.sentences)}]
                return
            if reply.stop_reason != "tool_use" or not calls:
                text = [b.to_dict() for b in reply.content if b.type != "tool_use"]
                if not any(b["type"] == "text" and b["text"].strip() for b in text) and not turn.sentences:
                    turn.say("Sorry, say that once more?")
                    text = [{"type": "text", "text": turn.sentences[-1]}]
                added.append({"role": "assistant", "content": text})
                return
            turn.flush()
            added.append({"role": "assistant", "content": [b.to_dict() for b in reply.content]})
            results = []
            for call in calls:
                body, failed = self._use(turn, call.name, call.input)
                self._note("tool", name=call.name, input=call.input, result=_for_record(body))
                results.append({"type": "tool_result", "tool_use_id": call.id, "is_error": failed,
                                "content": json.dumps(body, ensure_ascii=False)})
            added.append({"role": "user", "content": results})

    def _ask(self, turn: Turn, added: list[dict], last: bool):
        """One call to the AI. It answers in words, asks for tools, or both."""
        s = self.settings
        with turn.trace.step("think", model=s.model, effort=s.effort, history=len(self.messages + added)) as step:
            thoughts = self.show_thoughts and not self._thoughts_refused
            try:
                reply = self._stream(turn, step, added, last, thoughts)
            except anthropic.BadRequestError:
                if not thoughts:
                    raise
                # Seeing the thinking is only a nice extra, so carry on without it.
                self._thoughts_refused = True
                reply = self._stream(turn, step, added, last, False)
            if reply is None:
                step.end("stopped")
            else:
                step.set(stop=reply.stop_reason, tools=[{"name": b.name, "input": b.input} for b in reply.content if b.type == "tool_use"])
        return reply

    def _stream(self, turn: Turn, step, added: list[dict], last: bool, thoughts: bool):
        s = self.settings
        extra = {"provider": {"order": ["anthropic"]}} if s.provider == "openrouter" else None
        cost = None
        with self.client.messages.stream(
            model=s.model, max_tokens=4000, system=self.system, tools=TOOLS,
            tool_choice={"type": "none"} if last else {"type": "auto"},
            output_config={"effort": s.effort}, cache_control={"type": "ephemeral"},
            messages=self.messages + added, extra_body=extra,
            **({"thinking": {"type": "adaptive", "display": "summarized"}} if thoughts else {}),
        ) as stream:
            for event in stream:
                if turn.cancelled:
                    # Usage isn't final yet, so record what the start of the reply reported.
                    self._charge(turn, step, stream.current_message_snapshot.usage)
                    return None
                if event.type == "text":
                    turn.feed(event.text)
                    step.add("text", event.text)
                elif event.type == "thinking":
                    step.add("thought", event.thinking)
                elif event.type == "message_delta":
                    cost = getattr(event.usage, "cost", None)  # OpenRouter reports the real cost here
            reply = stream.get_final_message()
        self._charge(turn, step, reply.usage, cost)
        return reply

    def _charge(self, turn: Turn, step, usage, reported=None) -> None:
        if not isinstance(reported, (int, float)):
            pin, pout = self.settings.price
            reported = ((usage.input_tokens or 0) * pin + (usage.cache_creation_input_tokens or 0) * pin * 1.25
                        + (usage.cache_read_input_tokens or 0) * pin * 0.1 + (usage.output_tokens or 0) * pout) / 1e6
        turn.cost += reported
        self.memory.add_spend(reported)
        step.set(cost=reported, tokens={"new": (usage.input_tokens or 0) + (usage.cache_creation_input_tokens or 0),
                                        "reused": usage.cache_read_input_tokens or 0, "written": usage.output_tokens or 0})

    # Tools
    def _use(self, turn: Turn, name: str, args) -> tuple[dict, bool]:
        problem = f"There is no tool called {name}." if name not in _SCHEMAS else check(args, _SCHEMAS[name])
        if problem:
            with turn.trace.step("tool", tool=name, input=args, result={"error": problem}):
                return {"error": problem}, True
        try:
            result = self._run(turn, name, args)
        except Exception:
            log.exception("Tool %s failed", name)
            return {"error": "That didn't work. Carry on without it."}, True
        return result, "error" in result

    def _run(self, turn: Turn, name: str, args: dict) -> dict:
        with turn.trace.step("tool", tool=name, input=args) as step:
            result = getattr(self, f"_do_{name}")(turn, step, **args)
            step.set(result=_for_record(result))
        return result

    def _do_find_places(self, turn: Turn, step, say_first: str = "", title: str = "", more: bool = False, leave_out: list[str] = (), **search) -> dict:
        self._say_no(leave_out)
        if say_first and not turn.sentences:
            turn.say(say_first)
        if search.get("adventure") == "surprise" and not turn.open_to_anything:
            search["adventure"] = "mix"
        self._drop_times(turn, search)
        if more and search.get("names"):  # more of what they've seen isn't more
            search["names"] = [n for n in search["names"] if norm(n) not in self._shown]
        names = search.get("names")
        result = self._search(turn, step, turn.seen if more or turn.wants_more else frozenset(), say_first, search)
        self._found.update(p["id"] for p in result["places"])
        turn.stuck = not result["places"] and not turn.listed and not search.get("newly_opened") and not names
        if result["places"] and not turn.cancelled:
            found = [self.places.by_id[p["id"]] for p in result["places"]]
            self.places.add_photos(found)
            self._shown.update(norm(p["name"]) for p in found)
            items = [self._item(d) for d in result["places"]]
            if (more or turn.wants_more) and (stop := self._stop_for(search["query"])) is not None:  # "other ice cream places" changes that stop, not the plan
                self._replace_stops([{**s, "items": self._with_older(items, s["items"]), "chosen": None, "suggested": items[0]["place"]["id"]} if i == stop else s
                                     for i, s in enumerate(self.screen["stops"])], turn, step)
                return {**result, "plan": f"These were added to stop {stop + 1} of the plan on their screen, above the earlier ones. The other stops stay as they were."}
            if turn.listed:  # a second search in the same turn adds to the list
                known = {i["place"]["id"] for i in self.screen["items"]}
                fresh = [i for i in items if i["place"]["id"] not in known]
                items = fresh + self.screen["items"] if names else self.screen["items"] + fresh  # what it looked up by name comes first
                title = self.screen["title"]
            if not turn.planned:  # a plan from this turn stays
                self.screen = {"kind": "places", "title": speakable(title) or "Places to try", "items": items[:12]}
                turn.listed = True
        return result

    def _say_no(self, names: list[str]) -> None:
        """Keep places they turned down out of this conversation, and take them off a plan that's on the screen."""
        self._no.update(n for n in names if norm(n))
        if names and self._stop(0):
            def fine(p: dict) -> bool:
                return not any(goes_by(p["name"], n) for n in names)
            self._replace_stops([{**s, "items": [i for i in s["items"] if fine(i["place"])],
                                  **{k: None for k in ("chosen", "suggested") if s[k] and not fine(self.places.by_id[s[k]])}} for s in self.screen["stops"]])

    def _search(self, turn: Turn, step, seen: frozenset[str], say_first: str, search: dict) -> dict:
        """Search for places. For ones that opened lately it asks the web too, and looks up the names it gives."""
        names, web_notes, phrase = search.get("names"), {}, search.get("google_search", "")
        # If they now ask for a place by name, an earlier no doesn't count.
        asked = [search.get("query") or "", *(names or [])]
        search = {**search, "said_no": frozenset(n for n in self._no if not any(goes_by(a, n) for a in asked))}
        with ThreadPoolExecutor(1) as side:
            looking = None
            if search.get("newly_opened") and not names and not turn.searched_web:  # Google can't say when a place opened
                where = self.places.by_id.get(search.get("near"), {}).get("area") or search.get("near") or self.places.city["city"]
                looking = side.submit(self._run, turn, "search_web", {"say_first": say_first, "question": f"Which new {search.get('query') or 'restaurants and cafes'} "
                                      f"opened in {where} in the last three months? Give each one's exact name, area and opening date. "
                                      "Before the notes, write one line with only the exact names, like this. Names: First Cafe; Second Cafe"})
            result = self.places.find(self.person, here=self.here, seen=seen, tell=step.set, **search)
            if looking:
                web_notes = looking.result()
        if search.get("newly_opened") and not names:
            result["web"] = web_notes or "Already searched this turn."
            if names := web.names_in(web_notes.get("notes", "")):  # look them up straight away, and put them first
                with turn.trace.step("tool", tool="look_up_names", input={"names": names}) as also:
                    known = self.places.find(self.person, here=self.here, tell=also.set, **{**search, "names": names})
                ids = {p["id"] for p in known["places"]}
                result["places"] = (known["places"] + [p for p in result["places"] if p["id"] not in ids])[:8]
                result["total_matches"] = len(result["places"])
                result["not_found"] = known.get("not_found", [])
                result.pop("hint", None)
            result["next"] = ("Suggest first from the places the web says opened lately. The ones that may be new only have few "
                              "ratings, so say it's a guess. Places not found have no known hours or distance.")
        result["google_phrase"] = phrase
        return result

    def _item(self, found: dict) -> dict:
        """One place from a search, as the screen needs it."""
        p = self.places.by_id[found["id"]]
        return {"place": p, "why": p["known_for"], "km": found.get("km"), "lane": found.get("lane", "").split(":")[0], "new": found.get("newness", "")}

    # Plans with several stops
    def _do_plan_stops(self, turn: Turn, step, stops: list[dict], say_first: str = "", title: str = "", near: str = "",
                       max_km: float | None = None, more: bool = False, leave_out: list[str] = (), **shared) -> dict:
        self._say_no(leave_out)
        if not 2 <= len(stops) <= plan.MOST:
            return {"error": f"A plan has two to {plan.MOST} stops. For one, use find_places. For more, plan the first ones and say so."}
        if say_first and not turn.sentences:
            turn.say(say_first)
        before = self._by_name(self.screen["stops"]) if self._stop(0) else {}
        named = {id(s): name for name, s in self._by_name(stops).items()}
        areas = {i: at for i, s in enumerate(stops) if (at := self.places.locate(s.get("near"), None)[0])}  # stops with an area of their own
        running: dict[str, Future] = {}  # two stops for the same food need only one search
        seen = turn.seen if more else frozenset()  # only when the AI says so: "where are the other stops?" isn't asking for new places
        # The AI likes to spend the sparks on the stops: "evening snacks" became "Chinese snacks", and then every choice was Chinese.
        talk = norm(" ".join([self._last, *(t["text"] for t in self.memory.recent_talk(self.person)), *(f["value"] for f in self.memory.facts(self.person))]))
        unasked = [] if OPEN.search(self._last) or not self._last.isascii() else [s for s in self._sparks if f" {norm(s)} " not in f" {talk} "]

        def look(stop: dict, around: str, reach: float | None) -> dict:
            search = {"query": stop["what"] if stop.get("query") is None else stop["query"], "google_search": stop.get("google_search", "")}
            self._drop_times(turn, search)
            for k, v in search.items():
                for s in unasked:
                    v = " ".join(re.sub(rf"\b{re.escape(s)}\b", " ", v, flags=re.I).split())
                search[k] = v
            search.update(shared | {k: stop[k] for k in OWN if k in stop}, near=around or None, max_km=reach)
            with lock:
                same = json.dumps(search, sort_keys=True)
                first = same not in running
                future = running.setdefault(same, Future())
            if not first:
                return future.result()
            try:
                future.set_result(search_once(stop, around, search))
            except Exception as e:
                future.set_exception(e)
            return future.result()

        def search_once(stop: dict, around: str, search: dict) -> dict:
            shown = {**search, "near": self.places.by_id[around]["name"]} if around in self.places.by_id else search
            with turn.trace.step("tool", tool="find_stop", input={"what": stop["what"], **{k: v for k, v in shown.items() if v}}) as also:
                return self._search(turn, also, seen, say_first, search)

        lock = threading.Lock()

        def first_look(stop: dict) -> tuple[list[dict], str | None, dict]:
            """What can be chosen at this stop, what they've chosen already, and what to tell the AI about the search."""
            old = before.get(named[id(stop)])
            settled = stop.get("place_id")
            if settled and settled not in self._found:
                return [], None, {"problem": f"{settled} isn't a place you found."}
            if settled:
                items = old["items"] if old and any(i["place"]["id"] == settled for i in old["items"]) else [self._item({"id": settled})]
                return items, settled, {}
            if old and stop.get("keep"):
                return old["items"], old["chosen"], {}
            got = look(stop, stop.get("near") or near, stop.get("max_km") or max_km)
            items = [self._item(d) for d in got["places"]]
            if more and (old or (i := self._stop_for(stop.get("query") or stop["what"])) is not None):
                items = self._with_older(items, (old or self._stop(i))["items"])
            return items, None, got

        with ThreadPoolExecutor(plan.MOST) as pool:  # every stop at the same time
            found = list(pool.map(first_look, stops))
        options, chosen, got = (list(x) for x in zip(*found))

        def best() -> list[dict | None]:
            return plan.together([[i["place"] for i in items] for items in options], {i: self.places.by_id[c] for i, c in enumerate(chosen) if c}, areas)

        way = best()
        # With no area to go by, each stop's best places can be on opposite sides of the city. Then look again around the first one.
        anchor = next((i for i, p in enumerate(way) if p), None)
        far = [i for i, p in enumerate(way) if p and i != anchor and got[i] and self.places.locate(stops[i].get("near") or near, self.here)[0] is None
               and plan.km(way[anchor]["at"], p["at"]) > plan.FAR]
        if far and not turn.cancelled:
            with ThreadPoolExecutor(plan.MOST) as pool:
                closer = list(pool.map(lambda i: look(stops[i], way[anchor]["id"], plan.FAR), far))
            for i, result in zip(far, closer):
                close = [self._item({**d, "km": None}) for d in result["places"]]
                ids = {i["place"]["id"] for i in close}
                options[i] = close + [x for x in options[i] if x["place"]["id"] not in ids][:max(0, 8 - len(close)) + sum(x.get("older", False) for x in options[i])]
            way = best()

        places = [i["place"] for items in options for i in items]
        self._found.update(p["id"] for p in places)
        if not places:
            turn.stuck = True
            return {"error": "Nothing fits any of these stops. Be honest about that, then use offer_styles."}
        if not turn.cancelled:
            self.places.add_photos(list({p["id"]: p for p in places}.values()))
            self._shown.update(norm(p["name"]) for p in places)
            self.screen = {"kind": "plan", "title": speakable(title) or ", then ".join(s["what"] for s in stops), "id": f"{turn.number}.{step.row['id']}", "stops": [
                {"what": speakable(s["what"]).capitalize(), "query": s.get("query") or "", "items": items, "chosen": c, "suggested": p and p["id"],
                 "own_area": i in areas} for i, (s, items, c, p) in enumerate(zip(stops, options, chosen, way))]}
            turn.planned, turn.listed, turn.stuck = True, False, False
        step.set(names=[p["name"] for p in way if p], km=round(plan.length(way), 1), again=[stops[i]["what"] for i in far])
        suggested = [{"stop": n, "what": s["what"], "place_id": p["id"], "name": p["name"], "area": p["area"]}
                     for n, (s, p) in enumerate(zip(stops, way), 1) if p]
        return {
            "stops": [{"stop": n, "what": s["what"], **{k: g[k] for k in ("problem", "area_not_recognised", "widened", "only_similar", "web", "not_found") if k in g},
                       **({"they_chose": c} if c else {}), "places": self._for_plan(items, g, options[n - 2] if n > 1 else [])}
                      for n, (s, items, c, g) in enumerate(zip(stops, options, chosen, got), 1)],
            "goes_well_together": suggested, "km_between_them_in_all": f"about {plan.length(way):.1f}, straight line",
            "next": "Everything is on their screen, stop by stop, and they choose there. So don't choose for them or show anything else now. Say aloud the "
                    "one place you'd pick for each stop, in order. Take those in goes_well_together, unless another clearly suits them better. The "
                    "distance given is only for those. For any other pair, use km_from_stop_before. Never turn it into minutes. If a stop has no places, say so."}

    def _for_plan(self, items: list[dict], got: dict, before: list[dict]) -> list[dict]:
        """A stop's first few places for the AI, in the order of the screen, with how far each is from every choice at the stop before."""
        told = {d["id"]: d for d in got.get("places", [])}
        before = [i["place"] for i in before[:plan.LOOK_AT]]
        return [{**(told.get(p["id"]) or self.places.describe(p, None, {}, {}, None)),
                 **({"km_from_stop_before": {b["name"]: round(km(b["at"], p["at"]), 1) for b in before}} if before else {})}
                for p in (i["place"] for i in items[:plan.LOOK_AT])]

    @staticmethod
    def _by_name(stops: list[dict]) -> dict[tuple[str, int], dict]:
        """Stops by what they're for. Two can be for the same thing, so each also has its turn."""
        out, count = {}, Counter()
        for s in stops:
            name = norm(s["what"])
            out[name, count[name]] = s
            count[name] += 1
        return out

    def _stop(self, number) -> dict | None:
        """A stop of the plan on the screen, counted from 0."""
        stops = self.screen["stops"] if self.screen and self.screen["kind"] == "plan" else []
        return stops[number] if isinstance(number, int) and 0 <= number < len(stops) else None

    @staticmethod
    def _with_older(items: list[dict], older: list[dict]) -> list[dict]:
        """New choices for a stop, with the earlier ones after them. More means more, so nothing they've seen goes away."""
        ids = {i["place"]["id"] for i in items}
        return (items + [{**i, "older": True} for i in older if i["place"]["id"] not in ids])[:30]

    def _stop_for(self, query: str) -> int | None:
        """The stop of the plan on the screen that a search is about."""
        def alike(a: str, b: str) -> bool:
            return min(len(a), len(b)) > 2 and (a.startswith(b) or b.startswith(a))
        stops = self.screen["stops"] if self._stop(0) else []
        fits = [i for i, s in enumerate(stops) if any(alike(a, b) for a in words(query) for b in words(f"{s['what']} {s['query']}"))]
        return min(fits, key=lambda i: stops[i]["chosen"] is not None, default=None)

    def _replace_stops(self, stops: list[dict], turn: Turn | None = None, step=None) -> None:
        """Change the plan on the screen. With a step it counts as a new plan, so the page forgets what was tapped before."""
        self.screen = {**self.screen, "stops": stops, **({"id": f"{turn.number}.{step.row['id']}"} if step else {})}
        if turn:
            turn.planned = True

    def _pick(self, picks: dict[int, str | None]) -> list[int]:
        """Note what they chose at each stop. Returns the stops where that place isn't on offer."""
        if not self.screen or self.screen["kind"] != "plan":
            return list(picks)
        fits = {i: p for i, p in picks.items() if (s := self._stop(i)) and (p is None or any(x["place"]["id"] == p for x in s["items"]))}
        self._replace_stops([{**s, "chosen": fits.get(i, s["chosen"])} for i, s in enumerate(self.screen["stops"])])
        return [i for i in picks if i not in fits]

    def _settle(self, by: str, why: str) -> str:
        """Save every chosen stop as planned, and show the route. Returns the plan in words, or nothing if no stop was chosen."""
        stops = [(s["what"], self.places.by_id[s["chosen"]]) for s in self.screen["stops"] if s["chosen"]] if self._stop(0) else []
        if not stops:
            return ""
        for _, p in stops:
            self.memory.log_visit(self.person, p, "planned", by=by, why=why)
        items = []
        for n, (what, p) in enumerate(stops):
            away = km(stops[n - 1][1]["at"], p["at"]) if n else 0
            items.append({"place": p, "why": what + (f", {'about ' if not p['exact'] else ''}{away:.1f} km from the last stop" if n else "")})
        going = ", then ".join(f"{p['name']} in {p['area']} for {what.lower()}" for what, p in stops)
        self.screen = {"kind": "route", "title": self.screen["title"], "items": items, "saved": going}
        return going

    def _do_update_plan(self, turn: Turn, step, picks: list[dict], go: bool = False, open: int | None = None) -> dict:
        if self.screen and self.screen.get("saved"):
            return {"ok": True, "already_saved_as_planned": self.screen["saved"], "next": "Nothing is left to do, and nothing went wrong."}
        if not self._stop(0):
            return {"error": "There is no plan on the screen. Use plan_stops first."}
        if open is not None:
            if not self._stop(open - 1):
                return {"error": "There is no such stop."}
            self.screen = {**self.screen, "open": open - 1, "id": f"{turn.number}.{step.row['id']}"}
            if not picks and not go:
                return {"ok": True, "now_open": self._stop(open - 1)["what"], "on_offer": [i["place"]["name"] for i in self._stop(open - 1)["items"]][:8]}
        wanted = {p["stop"] - 1: p["place_id"] for p in picks}
        if turn.planned:  # they've only just been shown these, so this can't be their choice. Take it as what the guide would pick
            self._replace_stops([{**s, "suggested": wanted[i]} if any(x["place"]["id"] == wanted.get(i) for x in s["items"]) else s
                                 for i, s in enumerate(self.screen["stops"])])
            return {"ok": True, "marked_as_your_picks": True, "next": "Nothing is chosen or saved yet. Now say aloud what you'd pick."}
        if wrong := self._pick(wanted):
            return {"error": f"Not on offer at stop {', '.join(str(i + 1) for i in wrong)}. Use place ids from that stop, or plan_stops with place_id."}
        self.screen = {k: v for k, v in self.screen.items() if k != "open"} | {"id": f"{turn.number}.{step.row['id']}"}  # so the page takes these over from what was tapped before
        chosen = [self.places.by_id[s["chosen"]]["name"] if s["chosen"] else None for s in self.screen["stops"]]
        step.set(names=[c for c in chosen if c])
        if go:
            going = self._settle(by="guide", why=self._last)
            return {"ok": True, "saved_as_planned": going} if going else {"error": "Nothing is chosen yet."}
        left = [s["what"] for s in self.screen["stops"] if not s["chosen"]]
        return {"ok": True, "chosen": [c for c in chosen if c], "still_to_choose": left}

    def _drop_times(self, turn: Turn, search: dict) -> None:
        """The AI likes to add "breakfast" to a search because it's morning. Keep that only if they brought it up."""
        if turn.mentions_time:
            return
        for k in ("query", "google_search", "twist_search"):
            if search.get(k):
                search[k] = " ".join(WHEN.sub(" ", search[k]).split()).strip(" ,")

    def _do_check_place(self, turn: Turn, step, say_first: str, place_ids: list[str], question: str) -> dict:
        if not turn.sentences:
            turn.say(say_first)
        known = [self.places.by_id[i] for i in dict.fromkeys(place_ids) if i in self._found][:4]
        if not known:
            return {"error": "Use place ids from find_places."}
        step.set(names=[p["name"] for p in known])
        with ThreadPoolExecutor(4) as pool:
            checked = list(pool.map(lambda p: self.places.check(p, question), known))
        if any(isinstance(p.get("reviews"), list) for p in checked):
            note = "These are only a few of the reviews, so not mentioned doesn't mean no. Trust recent ones more."
        else:
            note = ("No reviews came through, so don't say or suggest that you read any. Answer from the details above. If they "
                    "don't settle it and it matters, use search_web once, or say plainly that you don't know.")
        return {"places": checked, "note": note}

    def _do_search_web(self, turn: Turn, step, say_first: str, question: str) -> dict:
        if turn.searched_web:
            return {"error": "One web search a turn is enough. Answer with what you have."}
        if not self.memory.count_use("web search", web.MONTHLY):
            return {"error": "The web searches for this month are used up."}
        if not turn.sentences:
            turn.say(say_first)
        turn.searched_web = True
        try:
            notes, sites, cost = web.search(self.settings, question, self.places.city["city"], f"{datetime.now():%d %B %Y}")
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            log.warning("Web search failed: %s", type(e).__name__)
            status = getattr(getattr(e, "response", None), "status_code", "")
            return {"error": f"The web search didn't work ({type(e).__name__} {status}). Say you couldn't look it up."}
        cost = cost if isinstance(cost, (int, float)) else 0.012  # an estimate on the high side
        turn.cost += cost
        self.memory.add_spend(cost, "Web search")
        step.set(cost=cost)
        if not notes:
            return {"error": "The web search came back empty. Say you couldn't find out. Don't say that there is nothing."}
        return {"notes": notes, "sites": sites, "next": "To suggest a place from these notes, first find it with find_places, "
                "using its name as the query and google_search."}

    def _do_offer_styles(self, turn: Turn, step, title: str, **where) -> dict:
        cards = self.places.styles(self.person, here=self.here, **where)
        if len(cards) < 2:
            return {"error": "There aren't enough places for that. Try without the area."}
        self.screen = {"kind": "styles", "title": speakable(title), "cards": cards}
        turn.listed = turn.stuck = False
        return {"ok": True, "on_screen": [c["label"] for c in cards]}

    def _do_show(self, turn: Turn, step, kind: str, title: str = "", items=(), lines=()) -> dict:
        turn.stuck = False
        if turn.planned:
            return {"error": "The plan is on their screen, for them to choose from. Leave it there and tell them what you'd pick."}
        if kind == "clear":
            self.screen = None
            return {"ok": True}
        if kind == "note":
            if not lines:
                return {"error": "A note needs lines."}
            self.screen = {"kind": kind, "title": title, "lines": [speakable(x) for x in lines[:8]]}
            return {"ok": True}
        found = [(self.places.by_id[i["place_id"]] if i["place_id"] in self._found else None, speakable(i["why"]))
                 for i in items]
        unknown = [i["place_id"] for i, (p, _) in zip(items, found) if p is None]
        if unknown or not found:
            return {"error": f"Use place ids from find_places. Not recognised: {unknown}"}
        self.screen = {"kind": kind, "title": title, "items": [{"place": p, "why": why} for p, why in found[:8]]}
        turn.listed = kind == "places"
        self.memory.note_suggested(self.person, [p for p, _ in found])
        step.set(names=[p["name"] for p, _ in found[:8]])
        return {"ok": True}

    def _do_remember(self, turn: Turn, step, kind: str, value: str) -> dict:
        new = self.memory.remember(self.person, kind, value, why=self._last)
        step.set(change=self.memory.changes(self.person, 1)[0])
        return {"ok": True, "fact_id": new}

    def _do_forget(self, turn: Turn, step, fact_id: int) -> dict:
        if not self.memory.forget_fact(self.person, fact_id, by="guide"):
            return {"error": "No such fact."}
        step.set(change=self.memory.changes(self.person, 1)[0])
        return {"ok": True}

    def _do_log_visit(self, turn: Turn, step, place: str, status: str, rating: int | None = None, note: str = "") -> dict:
        found = self.places.resolve(place)
        if found is None:
            if re.fullmatch(r"p\d+", place):
                return {"error": "No such place id."}
            found = {"key": self.places.key(place, ""), "name": place, "cuisines": []}
        if rating is not None:
            rating = min(5, max(1, rating))
        self.memory.log_visit(self.person, found, status, rating, note, why=self._last)
        step.set(change=self.memory.changes(self.person, 1)[0])
        return {"ok": True, "place": found["name"]}
