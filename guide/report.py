"""The conversation as a readable file, with what happened behind each reply, so it can be shared for feedback."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .config import Settings
from .memory import Memory
from .places import Places

INTRO = """\
This is what we both said, and what I did behind each reply. It has no keys and no exact location, but it does \
include what I know about you, so read it before you share it."""


def _args(args: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in args.items() if k != "say_first") or "anything"


def _tool(e: dict, places: Places) -> str:
    name, args, result = e["name"], e["input"], e["result"]
    if "error" in result:
        return f"{name} failed ({_args(args)}): {result['error']}"
    if name == "find_places":
        if "google_phrase" in result:  # what was really searched for
            args = {k: v for k, v in {**args, "google_search": result["google_phrase"]}.items() if v != ""}
        found = "; ".join(
            f"{p['name']} in {p['area']}" + (f" ({note})" if (note := ", ".join(filter(None, [p.get("for_them"), p.get("lane", "").split(":")[0]]))) else "") for p in result["places"])
        line = (f"Searched ({_args(args)}) around {result['searched_around']}. {result['total_matches']} matched. "
                f"Offered to the AI: {found or 'nothing'}.")
        if isinstance(found_online := result.get("web"), dict):
            line += f" Searched the web too: {found_online.get('error') or found_online['notes']}"
        if "plan" in result:
            line += f" {result['plan']}"
        if result.get("not_found"):
            line += f" Not found: {', '.join(result['not_found'])}."
        if result.get("widened"):
            line += " Looked beyond the area, because it had too few."
        if result.get("left_out_because_shown_before"):
            line += f" Left out {result['left_out_because_shown_before']} already shown."
        if result["left_out_because_visited"]:
            line += f" Left out as already visited: {', '.join(result['left_out_because_visited'])}."
        return line
    if name == "plan_stops":
        asked = [_args({k: v for k, v in s.items() if k != "what"}) for s in args["stops"]]  # what each stop's search was
        stops = "; ".join(f"{s['stop']}. {s['what']} ({asked[s['stop'] - 1]}): {', '.join(p['name'] for p in s['places']) or 'nothing'}" for s in result["stops"])
        return (f"Planned stops ({_args({k: v for k, v in args.items() if k != 'stops'})}). Offered to the AI: {stops}. Goes well together: "
                f"{', then '.join(p['name'] for p in result['goes_well_together'])}, {result['km_between_them_in_all']}.")
    if name == "update_plan" and "marked_as_your_picks" in result:
        return "Marked its own picks in the plan. Nothing was chosen or saved."
    if name == "update_plan":
        if "now_open" in result:
            return f"Opened the stop {result['now_open']} on the screen"
        if "already_saved_as_planned" in result:
            return "The plan was saved already"
        return f"Updated the plan: {result.get('saved_as_planned') or ', '.join(result['chosen'])}{' (saved as planned)' if 'saved_as_planned' in result else ''}"
    if name == "offer_styles":
        return f"Offered style cards ({args['title']}): {', '.join(result['on_screen'])}"
    if name == "show":
        # Place ids only mean something while the app is running, so give names.
        names = [f"{places.by_id[i['place_id']]['name'] if i['place_id'] in places.by_id else i['place_id']}: {i['why']}"
                 for i in args.get("items", [])]
        return f"Put on screen ({args['kind']}) {args.get('title', '')}: {'; '.join(names + list(args.get('lines', [])))}".rstrip(": ")
    if name == "check_place":
        found = "; ".join(f"{p['name']} ({p.get('reviews_used', 0)} reviews read)" for p in result["places"])
        return f"Looked closer at {found}. Question: {args['question']}"
    if name == "search_web":
        return f"Searched the web ({args['question']}). Sites: {', '.join(result['sites']) or 'none named'}. Notes: {result['notes']}"
    if name == "log_visit":
        return f"Saved a visit ({_args({**args, 'place': result['place']})})"
    return f"{name} ({_args(args)})"


def google_got(places: Places) -> str:
    got = places.google_got
    return f"- Google sent {got['places']} places: {got['reviews']} with reviews, {got['summaries']} with a summary"


def report(memory: Memory, person: str, settings: Settings, places: Places) -> str:
    zone = ZoneInfo(places.city["timezone"])

    def when(at: str) -> str:
        return f"{datetime.fromisoformat(at).astimezone(zone):%d %b %Y, %I:%M:%S %p}"

    events = memory.events(person)
    out = ["# Food guide conversation", "", INTRO, "", "## Setup", "",
           f"- AI model: {settings.model}, effort {settings.effort}",
           f"- Places known: {len(places.all)} (OpenStreetMap: {places.osm_status}, Google: {'on' if settings.google_key else 'off'})",
           *([google_got(places)] if places.google_got["places"] else []),
           *(f"- Map problem: {p}" for p in places.osm_problems),
           *([f"- Google problem: {places.google_problem}"] if places.google_problem else []),
           f"- Total AI spending: ${memory.spent():.4f}", "", "## What I know about you now", "",
           *memory.summary(person, talk=False).splitlines()[1:], "", "## Conversation", ""]
    # Talk from before this record was kept
    for t in memory.talk_before(person, events[0]["at"] if events else "9"):
        out += [f"**{'You' if t['who'] == 'them' else 'Guide'}** ({when(t['at'])}): {t['text']}", ""]
    for e in events:
        if e["kind"] == "opened":
            out += [f"### Opened the app, {when(e['at'])}", ""]
        elif e["kind"] == "said":
            how = [e.get("how"), f"{e['sure']:.0%} sure of the words" if e.get("sure") else None, e["language"]]
            if e.get("cut"):
                out += [f"- You interrupted at: \"{e['cut']}\"", ""]
            out += [f"**You** ({when(e['at'])}; {', '.join(filter(None, how))}): {e['text']}", ""]
        elif e["kind"] == "tool":
            out += [f"- {_tool(e, places)}", ""]
        elif e["kind"] == "problem":
            out += [f"- Problem: {e['what']}", ""]
        elif e["kind"] == "reply":
            first = f"first words after {e['first_words']} s, " if e["first_words"] is not None else ""
            early = ", stopped early" if e["stopped_early"] else ""
            out += [f"**Guide** ({first}finished in {e['seconds']} s, ${e['cost']:.5f}{early}): {e['text']}", ""]
    return "\n".join(out)
