"""Asks the real guide all the requests in requests.py, with your keys, and saves what it said.

    python -m checks.live                 all of them, stops at 0.15 dollars
    python -m checks.live --only 5        the first five
    python -m checks.live --cases 3,6,12  only these numbers
    python -m checks.live --cap 0.05      stop sooner

It uses its own empty memory, so your guide won't learn from it. The answers go in check-results.md.
"""

from __future__ import annotations

import argparse
import re
import tempfile
from collections import Counter
from dataclasses import replace
from pathlib import Path

from guide import config
from guide.agent import Guide
from guide.config import ROOT
from guide.memory import Memory, norm
from guide.places import Places
from guide.report import _tool, google_got

from .requests import CASES

OUT = ROOT / "check-results.md"


def look_for_problems(case: dict, turns: list[dict], used: list, guide: Guide) -> list[str]:
    out = []
    if any("plan" in e["result"] for e in turns[-1]["tools"]):
        used = [*used, "plan_stops"]  # a search that changed one stop is as good
    if not (set(case["wants"]) & set(used) or (None in case["wants"] and not used)):
        out.append(f"expected {' or '.join(w or 'no tool' for w in case['wants'])}, used {', '.join(used) or 'no tool'}")
    for t in turns:
        if len(t["said"].split()) > 90:
            out.append(f"{len(t['said'].split())} words is a lot to listen to")
        if re.search(r"[*#_]|https?:", t["said"]):
            out.append("symbols or a link in speech")
        if t["seconds"] > (25 if any(e["name"] == "search_web" or "web" in e["result"] for e in t["tools"]) else 15):
            out.append(f"took {t['seconds']} s")
        if re.search(r"(?i)brunch|breakfast|morning|christmas", " ".join(t["searches"])) and not re.search(
                r"(?i)brunch|breakfast|morning|christmas", " ".join(case["says"])):
            out.append("searched for a time of day they didn't ask about")
        for e in t["tools"]:
            if "error" in e["result"]:
                out.append(f"{e['name']} failed")
        did = [e["name"] for e in t["tools"] if "error" not in e["result"]]
        if "plan_stops" in did and {"update_plan", "show"} & {e["name"] for e in t["tools"] if not {"error", "marked_as_your_picks"} & set(e["result"])}:
            out.append("chose for them instead of leaving the plan on the screen")
        if t["problem"]:
            out.append(t["problem"])
    if case["rule"] == "fresh":
        picks = Counter(n for t in turns for n in t["picks"])
        if again := [n for n, c in picks.items() if c > 1]:
            out.append(f"suggested again: {', '.join(again)}")
    return out


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--only", type=int, default=len(CASES))
    args.add_argument("--cases", type=lambda s: {int(n) for n in s.split(",")}, default=None)
    args.add_argument("--cap", type=float, default=0.15)
    args = args.parse_args()
    settings = config.load()
    if not settings.api_key:
        raise SystemExit("There is no AI key in .env.")
    page, bad, asked = [f"# What the guide said to {len(CASES)} very different requests", ""], 0, 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        memory = Memory(Path(folder) / "check.db")
        settings = replace(settings, spend_limit=args.cap)
        # Google and web searches count towards the same monthly limits as the app.
        real = Memory(settings.db_path)
        memory.count_use = real.count_use
        memory.cache_get, memory.cache_put = real.cache_get, real.cache_put  # no need to download the city map again
        places = Places(settings.city_file, memory, settings.google_key)
        places.load_osm()
        page += [f"AI: {settings.model}. Google: {'on' if settings.google_key else 'off'}. Places known: {len(places.all)}.", ""]
        for n, case in enumerate(CASES[: args.only]):
            if args.cases and n + 1 not in args.cases:
                continue
            if memory.spent() >= args.cap:
                page += [f"Stopped at the ${args.cap} cap, before {case['name']}.", ""]
                break
            person = f"check{n}"
            for fact in case["facts"]:
                memory.remember(person, *fact)
            for name in case["been"]:
                memory.log_visit(person, places.resolve(name), "visited", 5)
            guide = Guide(settings, memory, places, person)
            page += [f"## {n + 1}. {case['name']}", ""]
            turns, used = [], []
            for say in case["says"]:
                before = len(memory.events(person))
                turn = guide.hear(say)
                guide._thread.join(90)
                events = memory.events(person)[before:]
                used = [e["name"] for e in events if e["kind"] == "tool"]
                said = " ".join(turn.sentences)
                spoken = f" {norm(said)} "
                tools = [e for e in events if e["kind"] == "tool"]
                turns.append({"said": said, "seconds": turn.seconds, "tools": tools,
                              "searches": [e["result"].get("google_phrase", "") for e in tools],
                              "problem": next((e["what"] for e in events if e["kind"] == "problem"), "" if turn.done else "never finished"),
                              "picks": {p["name"] for i in guide._found if f" {norm((p := places.by_id[i])['name'])} " in spoken}})
                page += [f"**You:** {say}", "", *(f"- {_tool(e, places)}" for e in events if e["kind"] == "tool"), "",
                         f"**Guide** ({turn.first_words} s to first words, {turn.seconds} s, ${turn.cost:.5f}): {said}", ""]
            problems = look_for_problems(case, turns, used, guide)
            asked, bad = asked + 1, bad + bool(problems)
            page += [f"> Check: {'; '.join(problems)}" if problems else "> Fine", ""]
            print(f"{n + 1:>2}. {case['name']}: {'; '.join(problems) or 'fine'}")
            OUT.write_text("\n".join(page), encoding="utf-8")  # as it goes, in case it's stopped
        spent = memory.spent()
        real.add_spend(spent, "Tests")  # so the app's own limit stays true
    last = f"{asked - bad} of {asked} fine. Spent ${spent:.4f}." + (f" Google problem: {places.google_problem}" if places.google_problem else "")
    if places.google_got["places"]:
        last += "\n\n" + google_got(places)[2:] + "."
    page[2:2] = [last, ""]
    OUT.write_text("\n".join(page), encoding="utf-8")
    print(f"\n{last}\nSaved in {OUT}")


if __name__ == "__main__":
    main()
