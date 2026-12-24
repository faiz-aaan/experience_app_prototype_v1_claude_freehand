"""The page: a voice orb, and an empty space the guide can put things in."""

from __future__ import annotations

from html import escape
from urllib.parse import quote, urlencode

import streamlit as st

from guide import config
from guide.memory import Memory
from guide.places import Places
from guide.voice import orb

LANGUAGES = {"English": "en-IN", "Tamil": "ta-IN", "Hindi": "hi-IN", "Telugu": "te-IN", "Malayalam": "ml-IN", "Kannada": "kn-IN"}
STYLE = """<style>
.block-container{max-width:720px;padding-top:2.2rem}
.shown{display:grid;gap:10px;margin-top:6px}
.shown h3{padding:0;margin:0 0 2px;font-size:1.15rem;text-align:center;font-weight:600}
.shown a{color:#0e5a37;font-weight:600}
.card{background:#fff;color:#12261c;border-radius:14px;padding:14px 16px;display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:12px}
.card.plain{grid-template-columns:minmax(0,1fr)}
.stop{width:30px;height:30px;border-radius:50%;background:#f6bd27;display:grid;place-items:center;font-weight:600}
.card b{font-size:1.1rem;font-weight:600}.card p{margin:2px 0 0}.card .facts{color:#46594e;font-size:.93rem}
.note{background:#fff;color:#12261c;border-radius:14px;padding:14px 18px}.note p{margin:5px 0;font-size:1.08rem}
.all a{display:block;text-align:center;color:#f6bd27;padding:8px}
</style>"""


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


def card(item: dict, stop: int | None) -> str:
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
    number = f'<div class="stop">{stop}</div>' if stop else ""
    return (f'<div class="card{"" if stop else " plain"}">{number}<div><b>{escape(p["name"])}</b><p>{escape(item["why"])}</p>'
            f'<p class="facts">{escape(" · ".join(f for f in facts if f))}</p>'
            f'<a href="{escape(map_link(p))}" target="_blank" rel="noopener">Open in Maps</a></div></div>')


def draw_screen(screen: dict | None) -> None:
    if not screen:
        return
    title = f"<h3>{escape(screen['title'])}</h3>" if screen["title"] else ""
    if screen["kind"] == "note":
        st.html(f'<div class="shown">{title}<div class="note">{"".join(f"<p>{escape(x)}</p>" for x in screen["lines"])}</div></div>')
        return
    items = screen["items"]
    route = screen["kind"] == "route"
    if screen["kind"] == "map":
        st.html(f'<div class="shown">{title}</div>')
        st.map([{"lat": i["place"]["at"][0], "lon": i["place"]["at"][1]} for i in items], size=60, color="#f6bd27", height=300)
        title = ""
        if not all(i["place"]["exact"] for i in items):
            st.caption("Some dots mark the neighbourhood, not the exact door. Open in Maps for the exact spot.")
    cards = "".join(card(i, n if route else None) for n, i in enumerate(items, 1))
    whole = f'<div class="all"><a href="{escape(route_link(items))}" target="_blank" rel="noopener">Open the whole route in Maps</a></div>' if route and len(items) > 1 else ""
    st.html(f'<div class="shown">{title}{cards}{whole}</div>')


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
    result = orb(
        key="orb", on_event_change=lambda: None, on_where_change=lambda: None,
        data={"lang": LANGUAGES[st.session_state.get("language", "English")], "turn": turn.number if turn else 0,
              "sentences": list(turn.sentences) if turn else [], "done": done},
    )
    if spot := result.where:
        guide_for(spot["person"]).here = (spot["lat"], spot["lng"])
    event = result.event
    if event and event["id"] != st.session_state.get("last_event"):
        st.session_state.last_event = event["id"]
        guide = guide_for(event["person"])
        guide.language = st.session_state.get("language", "English")
        st.session_state.replies = guide.hear(event.get("text")).number
        st.rerun()
    draw_screen(guide.screen if guide else None)
    if turn and done and st.session_state.get("polling"):
        st.rerun()  # the reply is complete, so stop refreshing


st.set_page_config(page_title="Food guide", page_icon=":material/restaurant:", layout="centered")
settings, memory, places = services()
st.html(STYLE)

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
with st.container(horizontal=True, horizontal_alignment="right"):
    about_you(current.person if current else None)
# Refresh quickly only while a reply is on its way.
st.session_state.polling = bool(current and current.turn and not current.turn.done)
st.fragment(talk, run_every=0.35 if st.session_state.polling else None)()
