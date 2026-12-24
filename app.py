"""The page: a voice orb, and an empty space the guide can put things in."""

from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote, urlencode

import streamlit as st

from guide import config
from guide.memory import Memory
from guide.places import Places
from guide.report import report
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
    return settings, memory, places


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


def card(item: dict, n: int, route: bool) -> str:
    p = item["place"]
    facts = [p["area"], ", ".join(c.title() for c in p["cuisines"][:3])]
    if p["veg"] == "only":
        facts.append("Pure veg")
    if p["price_each"]:
        facts.append(f"About ₹{p['price_each']} each")
    elif p["price_level"]:
        facts.append({"low": "Cheap", "mid": "Mid-range", "high": "Expensive"}[p["price_level"]])
    if p.get("rating"):
        facts.append(f"{p['rating']} on Google")
    number = f'<span class="n">{n}</span>' if route else ""
    listed = "".join(f"<li>{escape(f)}</li>" for f in facts if f)
    return (f'<article class="place c{(n - 1) % 4}">{number}<div class="what"><h3>{escape(p["name"])}</h3>'
            f'<p>{escape(item["why"])}</p></div><ul>{listed}</ul>'
            f'<a href="{escape(map_link(p))}" target="_blank" rel="noopener">Open in Maps</a></article>')


def draw_screen(screen: dict | None) -> None:
    if not screen:
        return
    title = f"<h2>{escape(screen['title'])}</h2>" if screen["title"] else ""
    if screen["kind"] == "note":
        lines = "".join(f"<li>{escape(x)}</li>" for x in screen["lines"])
        st.html(f'<div class="shown">{title}<ul class="note">{lines}</ul></div>')
        return
    items = screen["items"]
    route = screen["kind"] == "route"
    if screen["kind"] == "map":
        st.html(f'<div class="shown">{title}</div>')
        st.map([{"lat": i["place"]["at"][0], "lon": i["place"]["at"][1]} for i in items], size=60, color="#ff5a2b", height=340)
        title = ""
        if not all(i["place"]["exact"] for i in items):
            st.caption("Some dots mark the neighbourhood, not the exact door. Open in Maps for the exact spot.")
    cards = "".join(card(i, n, route) for n, i in enumerate(items, 1))
    whole = f'<a class="all" href="{escape(route_link(items))}" target="_blank" rel="noopener">Open the whole route in Maps</a>' if route and len(items) > 1 else ""
    st.html(f'<div class="shown">{title}<div class="{"route" if route else "places"}">{cards}</div>{whole}</div>')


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
        st.caption(f"AI spending so far: ${memory.spent():.3f} of your ${settings.spend_limit:.2f} limit.")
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


def talk() -> None:
    guide: Guide | None = st.session_state.get("guide")
    turn = guide.turn if guide else None
    # Copy `done` first: once it is true, no more sentences can arrive.
    done = turn.done if turn else True
    # Both halves are always here, and style.css rearranges them, because moving the orb would cut it off mid-sentence.
    with st.container(key="room"):
        talker, board = st.container(key="talker"), st.container(key="board")
    with talker:
        result = orb(
            key="orb", **{f"on_{name}_change": lambda: None for name in ("event", "where", "who", "trouble")},
            data={"person": st.session_state.get("person"), "lang": LANGUAGES[st.session_state.get("language", "English")], "turn": turn.number if turn else 0,
                  "sentences": list(turn.sentences) if turn else [], "done": done},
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
        st.session_state.replies = guide.hear(event.get("text"), **how).number
        st.rerun()
    if result.who and not st.session_state.get("person"):
        st.session_state.person = result.who["person"]
        st.rerun()
    with board:
        draw_screen(guide.screen if guide else None)
    if turn and done and st.session_state.get("polling"):
        st.rerun()  # the reply is complete, so stop refreshing


st.set_page_config(page_title="Food guide", page_icon=":material/restaurant:", layout="wide")
settings, memory, places = services()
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
    download(person)
    about_you(person)
# Refresh quickly only while a reply is on its way.
st.session_state.polling = bool(current and current.turn and not current.turn.done)
st.fragment(talk, run_every=0.35 if st.session_state.polling else None)()
