"""Looks something up on the open web, for what Google Places can't say, such as what has just opened."""

from __future__ import annotations

import re
from urllib.parse import urlparse

import requests

from .config import Settings

MONTHLY = 100  # searches. Each costs under one US cent.
ASK = """\
Search the web, then answer this for someone choosing where to eat in {city}: {question}

Today is {today}. Write at most 120 words of plain notes: names of places, their areas, dates, and what is said about them. \
Say which site each point comes from and how old it is. For new openings, name up to six that opened in the last three months, newest first. Leave out anything the results don't support. If they don't answer \
it, say so."""


def search(settings: Settings, question: str, city: str, today: str) -> tuple[str, list[str], float | None]:
    """Returns (notes, sites, cost in dollars if known)."""
    prompt = ASK.format(city=city, question=question, today=today)
    if settings.provider == "openrouter":
        r = requests.post(settings.base_url.rstrip("/") + "/v1/chat/completions", timeout=25,
                          headers={"Authorization": f"Bearer {settings.api_key}"},
                          json={"model": settings.model, "max_tokens": 3000, "reasoning": {"effort": "low"}, "messages": [{"role": "user", "content": prompt}],
                                "plugins": [{"id": "web", "engine": "exa", "max_results": 6}], "usage": {"include": True}})
        r.raise_for_status()
        reply = r.json()
        message = reply["choices"][0]["message"]
        cited = [a["url_citation"] for a in message.get("annotations") or [] if a.get("type") == "url_citation"]
        # Thinking can use up the whole reply. The pages it found still say something, so pass those on instead.
        notes = (message.get("content") or "").strip() or "\n".join(
            f"{c.get('title', '')}: {' '.join(c['content'].split())[:500]} ({c['url']})" for c in cited if c.get("content"))
        return notes, sites([c["url"] for c in cited]), (reply.get("usage") or {}).get("cost")
    r = requests.post(settings.base_url.rstrip("/") + "/v1/messages", timeout=40,
                      headers={"x-api-key": settings.api_key, "anthropic-version": "2023-06-01"},
                      json={"model": settings.model, "max_tokens": 3000, "messages": [{"role": "user", "content": prompt}],
                            "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 1}]})
    r.raise_for_status()
    text = [b for b in r.json()["content"] if b["type"] == "text"]
    links = [c["url"] for b in text for c in b.get("citations") or [] if c.get("url")]
    return "".join(b["text"] for b in text).strip(), sites(links), None


def names_in(notes: str) -> list[str]:
    """The place names in the notes: from the line that lists them, or else the ones in bold."""
    line = re.search(r"names?\W*:\W*(.+)", notes, re.I)
    found = line[1].split(";") if line else re.findall(r"\*\*([^*\n]{3,60})\*\*", notes)
    clean = (re.split(r"[,(:]", n)[0].strip(" *.-") for n in found)
    return list(dict.fromkeys(n for n in clean if 2 < len(n) < 60))[:6]


def sites(links: list[str]) -> list[str]:
    return list(dict.fromkeys(urlparse(u).netloc.removeprefix("www.") for u in links))[:6]
