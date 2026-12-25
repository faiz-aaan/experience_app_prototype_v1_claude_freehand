"""The page: a voice orb, and an empty space the guide can put things in."""

from __future__ import annotations

from base64 import b64encode
from datetime import datetime
from time import monotonic
from html import escape
from pathlib import Path
from urllib.parse import quote, urlencode

import streamlit as st

from guide import config
from guide.inside import inside, memory_now
from guide.memory import Memory
from guide.meter import meter
from guide.places import GOOGLE_MONTHLY, Places, shorten
from guide.report import report
from guide.screen import board
from guide.speech import Speech
from guide.styles import art_for
from guide.voice import orb

LANGUAGES = {"English": "en-IN", "Tamil": "ta-IN", "Hindi": "hi-IN", "Telugu": "te-IN", "Malayalam": "ml-IN", "Kannada": "kn-IN"}
STYLE = Path(__file__).with_name("style.css").read_text(encoding="utf-8")


def secrets() -> dict:
    try:
        return dict(st.secrets)
    except FileNotFoundError:
        return {}


@st.cache_resource
def services():
    settings = config.load(secrets())
    memory = Memory(settings.db_path)
    places = Places(settings.city_file, memory, settings.google_key)
    places.load_osm_in_background()
    return settings, memory, places, Speech(settings, memory, list(places.areas))


def where(p: dict) -> str:
    return f"{p['name']}, {p['address'] or p['area']}, {places.city['city']}"


def map_link(p: dict) -> str:
    return p.get("url") or "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": where(p)})


def route_link(items: list[dict]) -> str:
    stops = [where(i["place"]) for i in items]
    query = {"api": 1, "destination": stops[-1], "travelmode": "driving"}
    if len(stops) > 1:
        query["origin"] = stops[0]
    if len(stops) > 2:
        query["waypoints"] = "|".join(stops[1:-1])
    return "https://www.google.com/maps/dir/?" + urlencode(query, quote_via=quote)


def new_badge(new: str) -> str:
    return "Opening soon" if new.startswith("not open yet") else "New" if "opened lately" in new else "May be new" if new else ""


def on_board(item: dict) -> dict:
    """What the screen needs to know about one place."""
    p = item["place"]
    price = {"low": "₹", "mid": "₹₹", "high": "₹₹₹"}.get(p["price_level"], "")
    if p["price_each"]:
        price = f"About ₹{p['price_each']} each"
    elif p.get("price_range"):
        low, high = p["price_range"]
        price = f"₹{low:,}–{high:,}" if high else f"₹{low:,}+"
    has = ", ".join(k for k, v in (p.get("has") or {}).items() if v).capitalize()
    review = next((f"“{shorten(r['text'], 180)}” {r['by']}, {r['when']}, on Google Maps" for r in p.get("reviews") or [] if r["by"]), "")
    veg = {"only": "Pure veg", "no": "Non-veg"}.get(p["veg"], "")
    details = [("Address", p["address"] or f"{p['area']}, {places.city['city']}"), ("Hours", p["hours"] or "Not known, so call ahead"), ("Phone", p.get("phone")),
               ("Has", has), ("Review", review),
               ("Photo", p.get("photo_by") and f"{p['photo_by']}, on Google Maps")]
    return {"id": p["id"], "name": p["name"], "area": p["area"], "why": item["why"], "km": item.get("km"), "pick": item.get("pick", False),
            "lane": new_badge(item.get("new") or "") or {"hidden gem": "Hidden gem", "twist": "A twist"}.get(item.get("lane"), ""),
            "kind": ", ".join(c.capitalize() for c in p["cuisines"][:2]), "price": price, "veg": veg,
            "rating": p.get("rating"), "ratings": p.get("ratings"),
            "open": {True: "Open now", False: "Closed now"}.get(p.get("open_now"), ""),
            "details": [d for d in details if d[1]], "map": map_link(p), "image": p.get("image"), "art": art_for(p["cuisines"])}


def draw_screen(screen: dict | None) -> dict | None:
    """Show it, and return what they tapped."""
    if not screen:
        return None
    st.html('<span class="shown"></span>')  # tells style.css to make room
    data = {k: screen[k] for k in ("title", "kind", "lines", "cards") if k in screen}
    if screen["kind"] == "plan":
        data |= {"id": screen["id"], "open": screen.get("open"), "stops": [{**s, "items": [on_board(i) | {"at": i["place"]["at"], "exact": i["place"]["exact"], "older": i.get("older", False)} for i in s["items"]]}
                                               for s in screen["stops"]]}
    if items := screen.get("items"):
        data["items"] = [on_board(i) for i in items]
        if screen["kind"] == "route" and len(items) > 1:
            data["whole"] = route_link(items)
    if screen["kind"] == "map":
        st.map([{"lat": i["place"]["at"][0], "lon": i["place"]["at"][1]} for i in items], size=60, color="#ff5a2b", height=300)
        if not all(i["place"]["exact"] for i in items):
            st.caption("Some dots mark the neighbourhood, not the exact door. Open in Maps for the exact spot.")
        data["kind"] = "places"
    return board(key="board_view", data=data, on_tap_change=lambda: None).tap


def download(person: str | None) -> None:
    if person and memory.has_history(person):
        st.download_button(
            "Download chat", lambda: report(memory, person, settings, places), on_click="ignore",
            file_name=f"food-guide-chat-{datetime.now():%Y-%m-%d-%H%M}.md", mime="text/markdown", icon=":material/download:",
            help="What you both said, plus what I searched, showed and saved, and how long I took. Read it before you share it.")


def about_you(person: str | None) -> None:
    with st.popover("You", icon=":material/person:"):
        st.selectbox("Language", LANGUAGES, key="language")
        if person:
            facts, visits = memory.facts(person), memory.visits(person)
            st.markdown("**What I remember**")
            if not facts and not visits:
                st.caption("Nothing yet.")
            for f in facts:
                left, right = st.columns([5, 1], vertical_alignment="center")
                left.write(f"{f['kind'].replace('_', ' ').capitalize()}: {f['value']}")
                right.button("", icon=":material/close:", key=f"f{f['id']}", help="Forget this", type="tertiary",
                             on_click=memory.forget_fact, args=(person, f["id"]))
            for v in visits:
                left, right = st.columns([5, 1], vertical_alignment="center")
                left.write(f"{v['status'].capitalize()}: {v['name']}")
                right.button("", icon=":material/close:", key=f"v{v['id']}", help="Forget this", type="tertiary",
                             on_click=memory.forget_visit, args=(person, v["id"]))
            if facts or visits:
                st.button("Forget everything about me", on_click=forget_all, args=(person,))
        if speech.ready:
            st.caption("Voice mode has a better voice and hears you better, in any browser, for a few cents per 100 replies. Off, the app "
                       "uses your browser's own voice, which is free.")
        if st.session_state.get("voice_mode") and speech.problem:
            st.caption(f"Voice mode had a problem, so another voice may have stepped in. {speech.problem}")
        if places.google_problem:
            st.caption("Google Places isn't answering, so I'm using my own list. The reason is in Download chat.")
        if places.osm_status == "unavailable":
            st.caption("The wider city map hasn't loaded yet, so I'm using a smaller starter list of places. I'll keep trying.")


def forget_all(person: str) -> None:
    if guide := st.session_state.pop("guide", None):
        guide.stop()
    memory.forget_everything(person)


def guide_for(person: str) -> Guide:
    guide = st.session_state.get("guide")
    if guide is None or guide.person != person:
        guide = st.session_state.guide = Guide(settings, memory, places, person)
        # Reply numbers keep rising in one tab, so the orb never mistakes a new reply for an old one.
        guide._count = st.session_state.get("replies", 0)
    return guide


def voice_switched() -> None:
    st.session_state.voice_from = st.session_state.get("replies", 0)


def media_link(sound: bytes, kind: str, where: str) -> str:
    """An address the page can play. Streamlit keeps the file only while something still points at it.
    No slash in front, because a host such as Community Cloud serves the app from a folder and not from the top."""
    try:
        return st.runtime.get_instance().media_file_mgr.add(sound, kind, where).lstrip("/")
    except Exception:  # not a public part of Streamlit, so be ready for it to change
        return f"data:{kind};base64,{b64encode(sound).decode()}"


def clips(turn, language: str) -> list[str | None]:
    """The sound for each sentence so far: an address, None if it's still being made, or "" for the browser's own voice."""
    kept = st.session_state.get("clips")
    if not kept or kept[0] != turn.number:
        kept = st.session_state.clips = (turn.number, [])
    if turn.number <= st.session_state.get("voice_from", 0):  # said before they switched voice mode on
        return [""] * len(turn.sentences)
    made = kept[1]
    made += [speech.say(s, language) for s in list(turn.sentences)[len(made):]]
    return [None if not f.done() else media_link(*f.result(), f"voice.{turn.number}.{i}") if f.result() else "" for i, f in enumerate(made)]


def understand(event: dict, language: str) -> str | None:
    """The words in a recording. Tells the page what was heard, or why nothing was."""
    text = speech.hear(event["audio"], event.get("format", "webm"), language, event.get("seconds", 0))
    st.session_state.heard = {"id": event["id"], "text": text or "", "failed": text is None}
    if text is None:
        memory.add_event(event["person"], "problem", what=f"Voice mode couldn't listen. {speech.problem}")
    return text


def cost_card(turn) -> None:
    parts = memory.spent_on()
    google = {"used": memory.uses("google search"), "free": GOOGLE_MONTHLY} if settings.google_key else None
    with st.container(key="cost"):
        meter(key="meter", data={"spent": sum(parts.values()), "limit": settings.spend_limit, "parts": parts,
                                 "turn": turn.number if turn else 0, "google": google, "tight": bool(st.session_state.get("inside"))})


def how_it_thinks(guide) -> None:
    """The side panel. It needs the guide as it is now, so it's drawn each time the page refreshes."""
    if guide:
        guide.show_thoughts = bool(st.session_state.get("inside"))
    with st.container(key="side"):  # always here, so nothing else on the page moves when the panel opens
        if st.session_state.get("inside") and inside(key="inside_view", on_close_change=lambda: None, data={
                "traces": [t.snapshot() for t in list(guide.traces)[-6:]] if guide else [],
                "memory": memory_now(guide, places.city["timezone"]) if guide else None}).close:
            st.session_state.close_inside = True  # the switch is outside this part, so it's turned off in the next run
            st.rerun()


def talk() -> None:
    guide: Guide | None = st.session_state.get("guide")
    turn = guide.turn if guide else None
    # Copy `done` first: once it is true, no more sentences can arrive.
    done = turn.done if turn else True
    code = LANGUAGES[st.session_state.get("language", "English")]
    better = bool(st.session_state.get("voice_mode")) and speech.ready
    sounds = clips(turn, code[:2]) if better and turn else []
    poll = not done or None in sounds  # the page asks for another look while there is more to come
    # Both halves are always here, and style.css rearranges them, because moving the orb would cut it off mid-sentence.
    with st.container(key="room"):
        talker, stage = st.container(key="talker"), st.container(key="board")
    with talker:
        result = orb(
            key="orb", **{f"on_{name}_change": lambda: None for name in ("event", "where", "who", "trouble", "tick")},
            data={"person": st.session_state.get("person"), "lang": code, "better": better, "before": bool(turn and turn.number <= st.session_state.get("voice_from", 0)), "clips": sounds, "heard": st.session_state.get("heard"), "turn": turn.number if turn else 0,
                  "sentences": list(turn.sentences) if turn else [], "done": done, "poll": poll, "beat": monotonic()},
        )
    if spot := result.where:
        guide_for(spot["person"]).here = (spot["lat"], spot["lng"])
    if (trouble := result.trouble) and trouble["id"] != st.session_state.get("last_trouble"):
        st.session_state.last_trouble = trouble["id"]
        memory.add_event(trouble["person"], "problem", what=trouble["what"])
    event = result.event
    if event and event["id"] != st.session_state.get("last_event"):
        st.session_state.last_event = event["id"]
        guide = guide_for(event["person"])
        guide.language = st.session_state.get("language", "English")
        st.session_state.person = event["person"]
        how = {k: event[k] for k in ("how", "sure", "cut", "voice") if event.get(k)}
        began = monotonic()
        words = understand(event, code[:2]) if event.get("audio") else event.get("text")
        if event.get("audio"):
            how["listened"] = round(monotonic() - began, 1)
        if words or not event.get("audio"):  # with no words, the page asks them again
            st.session_state.replies = guide.hear(words, **how).number
        st.rerun()
    if result.who and not st.session_state.get("person"):
        st.session_state.person = result.who["person"]
        st.rerun()
    with stage:
        tap = draw_screen(guide.screen if guide else None)
    cost_card(turn)
    how_it_thinks(guide)
    if tap and tap["id"] != st.session_state.get("last_tap"):
        st.session_state.last_tap = tap["id"]
        if answer := guide.tap(tap["action"], **{k: tap[k] for k in ("place_id", "styles", "picks", "stop") if k in tap}):
            st.session_state.replies = answer.number
        st.rerun()
    if st.session_state.get("polling") and not poll:
        st.session_state.polling = False
        st.rerun()  # the reply is complete, so bring the rest of the page up to date too
    st.session_state.polling = poll


st.set_page_config(page_title="Food guide", page_icon=":material/restaurant:", layout="wide")
settings, memory, places, speech = services()
st.html(f"<style>{STYLE}</style>")

if not settings.provider:
    st.title("One thing before we talk")
    st.write("The guide needs an OpenRouter key. Copy `.env.example` to `.env`, "
             "put your key in it, then restart the app.")
    st.link_button("Get an OpenRouter key", "https://openrouter.ai/settings/keys")
    st.stop()

# This loads thousands of small files, which can take a minute the first time on Windows.
# It comes after the page is drawn, so there is something to see meanwhile.
with st.spinner("Waking up. The first start can take a minute or two."):
    from guide.agent import Guide

current = st.session_state.get("guide")
person = st.session_state.get("person")
with st.container(key="top", horizontal=True, vertical_alignment="center"):
    st.html(f'<p class="mark">Food guide <span>{escape(places.city["city"])}</span></p>')
    if speech.ready:
        st.toggle("Voice mode", key="voice_mode", on_change=voice_switched)
    if st.session_state.pop("close_inside", False):
        st.session_state.inside = False
    st.toggle("How it thinks", key="inside")
    download(person)
    about_you(person)
st.fragment(talk)()
