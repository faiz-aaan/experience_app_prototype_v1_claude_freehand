"""What the guide remembers about each person, kept in one SQLite file."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

# A new value replaces the old one for these; the other kinds add up.
SINGLE = {"name", "diet", "budget", "home_area", "work_area"}
KINDS = sorted(SINGLE | {"allergy", "like", "dislike", "about"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, person TEXT, kind TEXT, value TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS visits(id INTEGER PRIMARY KEY, person TEXT, place_key TEXT, name TEXT,
  area TEXT, cuisines TEXT, status TEXT, rating INTEGER, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS suggested(person TEXT, place_key TEXT, name TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS talk(id INTEGER PRIMARY KEY, person TEXT, who TEXT, text TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, person TEXT, kind TEXT, body TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS spend(at TEXT, usd REAL, what TEXT);
CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY, person TEXT, ref TEXT, did TEXT, kind TEXT, value TEXT,
  was TEXT, by TEXT, why TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, body TEXT, at TEXT);
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", (text or "").lower().replace("'", "").replace("’", "")).strip()


def ago(at: str) -> str:
    days = (now() - datetime.fromisoformat(at)).days
    return "today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"


class Memory:
    def __init__(self, path: Path | str):
        self.path = str(path)
        with closing(self._open()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            if "what" not in [c["name"] for c in db.execute("PRAGMA table_info(spend)")]:  # made by an older version
                db.execute("ALTER TABLE spend ADD COLUMN what TEXT")

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _run(self, sql: str, *args) -> int:
        with closing(self._open()) as db, db:
            return db.execute(sql, args).rowcount

    def _all(self, sql: str, *args) -> list[dict]:
        with closing(self._open()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    # Facts
    def facts(self, person: str) -> list[dict]:
        return self._all("SELECT * FROM facts WHERE person=? ORDER BY id", person)

    def remember(self, person: str, kind: str, value: str, why: str = "") -> int:
        """`why` is what they said that led to this."""
        value = value.strip()
        with closing(self._open()) as db, db:
            where = "person=? AND kind=?" + ("" if kind in SINGLE else " AND lower(value)=lower(?)")
            what = (person, kind) if kind in SINGLE else (person, kind, value)
            was = [r["value"] for r in db.execute(f"SELECT value FROM facts WHERE {where}", what)]
            db.execute(f"DELETE FROM facts WHERE {where}", what)
            new = db.execute(
                "INSERT INTO facts(person,kind,value,at) VALUES(?,?,?,?)",
                (person, kind, value, now().isoformat()),
            ).lastrowid
            did = "added" if not was else "kept" if norm(was[0]) == norm(value) else "changed"
            self._log(db, person, f"fact {new}", did, kind, value, was[0] if did == "changed" else "", "guide", why)
            return new

    def forget_fact(self, person: str, fact_id: int, by: str = "you", why: str = "") -> bool:
        rows = self._all("SELECT kind, value FROM facts WHERE person=? AND id=?", person, fact_id)
        if not rows:
            return False
        kind, value = rows[0]["kind"], rows[0]["value"]
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM facts WHERE person=? AND id=?", (person, fact_id))
            # Forgotten means forgotten, so the log of changes loses the words too.
            db.execute("UPDATE changes SET value='', was='', why='' WHERE person=? AND kind=? AND (?=1 OR lower(value)=lower(?))",
                       (person, kind, int(kind in SINGLE), value))
            self._log(db, person, f"fact {fact_id}", "forgot", kind, "", "", by, why)
        return True

    @staticmethod
    def _log(db, person: str, ref: str, did: str, kind: str, value: str, was: str, by: str, why: str) -> None:
        db.execute("INSERT INTO changes(person,ref,did,kind,value,was,by,why,at) VALUES(?,?,?,?,?,?,?,?,?)",
                   (person, ref, did, kind, value, was, by, why[:200], now().isoformat()))

    def changes(self, person: str, limit: int = 30) -> list[dict]:
        """Every change to the memory, the newest first."""
        return self._all("SELECT * FROM changes WHERE person=? ORDER BY id DESC LIMIT ?", person, limit)

    def forget_everything(self, person: str) -> None:
        for table in ("facts", "visits", "suggested", "talk", "events", "changes"):
            self._run(f"DELETE FROM {table} WHERE person=?", person)

    # Places
    def visits(self, person: str) -> list[dict]:
        return self._all("SELECT * FROM visits WHERE person=? ORDER BY id DESC", person)

    def log_visit(self, person: str, place: dict, status: str, rating=None, note: str = "",
                  by: str = "guide", why: str = "") -> None:
        """Record a plan or a visit. An outcome closes the open plan for the same place."""
        with closing(self._open()) as db, db:
            planned = db.execute("SELECT 1 FROM visits WHERE person=? AND place_key=? AND status='planned'", (person, place["key"])).fetchone()
            db.execute(
                "DELETE FROM visits WHERE person=? AND place_key=? AND status='planned'",
                (person, place["key"]),
            )
            new = db.execute(
                "INSERT INTO visits(person,place_key,name,area,cuisines,status,rating,note,at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (person, place["key"], place["name"], place.get("area") or "",
                 ",".join(place.get("cuisines") or []), status, rating, note, now().isoformat()),
            ).lastrowid
            self._log(db, person, f"visit {new}", "changed" if planned and status != "planned" else "added", status, place["name"],
                      "planned" if planned and status != "planned" else "", by, why)

    def forget_visit(self, person: str, visit_id: int, by: str = "you") -> bool:
        rows = self._all("SELECT name, status FROM visits WHERE person=? AND id=?", person, visit_id)
        if not rows:
            return False
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM visits WHERE person=? AND id=?", (person, visit_id))
            db.execute("UPDATE changes SET value='', was='', why='' WHERE person=? AND ref LIKE 'visit %' AND value=?", (person, rows[0]["name"]))
            self._log(db, person, f"visit {visit_id}", "forgot", rows[0]["status"], "", "", by, "")
        return True

    def suggestions(self, person: str, days: int = 21) -> list[dict]:
        """Places it suggested lately, by name, the newest first."""
        since = (now() - timedelta(days=days)).isoformat()
        return self._all("SELECT name, max(at) at FROM suggested WHERE person=? AND at>? GROUP BY place_key ORDER BY at DESC", person, since)

    def note_suggested(self, person: str, places: list[dict]) -> None:
        for p in places:
            self._run("INSERT INTO suggested VALUES(?,?,?,?)", person, p["key"], p["name"], now().isoformat())

    def recently_suggested(self, person: str, days: int = 21) -> dict[str, str]:
        since = (now() - timedelta(days=days)).isoformat()
        rows = self._all(
            "SELECT place_key, max(at) at FROM suggested WHERE person=? AND at>? GROUP BY place_key", person, since)
        return {r["place_key"]: r["at"] for r in rows}

    # Conversation
    def add_talk(self, person: str, who: str, text: str) -> None:
        self._run("INSERT INTO talk(person,who,text,at) VALUES(?,?,?,?)", person, who, text, now().isoformat())

    def recent_talk(self, person: str, limit: int = 8) -> list[dict]:
        return self._all("SELECT * FROM talk WHERE person=? ORDER BY id DESC LIMIT ?", person, limit)[::-1]

    def talk_before(self, person: str, at: str) -> list[dict]:
        return self._all("SELECT * FROM talk WHERE person=? AND at<? ORDER BY id", person, at)

    # What happened behind the conversation, for the download
    def add_event(self, person: str, kind: str, **body) -> None:
        self._run("INSERT INTO events(person,kind,body,at) VALUES(?,?,?,?)",
                  person, kind, json.dumps(body, ensure_ascii=False), now().isoformat())

    def events(self, person: str) -> list[dict]:
        rows = self._all("SELECT * FROM events WHERE person=? ORDER BY id", person)
        return [{**json.loads(r["body"]), "kind": r["kind"], "at": r["at"]} for r in rows]

    def has_history(self, person: str) -> bool:
        return bool(self._all("SELECT 1 FROM talk WHERE person=? UNION SELECT 1 FROM events WHERE person=? LIMIT 1",
                              person, person))

    # Spending is shared by everyone who uses this copy of the app.
    def add_spend(self, usd: float, what: str = "Thinking") -> None:
        self._run("INSERT INTO spend(at,usd,what) VALUES(?,?,?)", now().isoformat(), usd, what)

    def spent_on(self) -> dict[str, float]:
        """Spending by what it was for, the largest first. Older entries didn't say."""
        rows = self._all("SELECT coalesce(what,'Earlier') what, sum(usd) usd FROM spend GROUP BY 1 HAVING usd>0 ORDER BY usd DESC")
        return {r["what"]: r["usd"] for r in rows}

    def uses(self, name: str) -> int:
        """How often something was counted this month."""
        rows = self._all("SELECT body FROM cache WHERE key=?", f"uses:{name}:{now():%Y-%m}")
        return int(rows[0]["body"]) if rows else 0

    def spent(self) -> float:
        return self._all("SELECT coalesce(sum(usd),0) s FROM spend")[0]["s"]

    def count_use(self, name: str, limit: int) -> bool:
        """Count one use this month. False means the limit is reached, and nothing was counted."""
        key = f"uses:{name}:{now():%Y-%m}"
        with closing(self._open()) as db, db:
            db.execute("INSERT OR IGNORE INTO cache VALUES(?,'0',?)", (key, now().isoformat()))
            return db.execute("UPDATE cache SET body=CAST(body AS INTEGER)+1 WHERE key=? AND CAST(body AS INTEGER)<?",
                              (key, limit)).rowcount > 0

    # Cache for place data
    def cache_get(self, key: str, max_days: float) -> str | None:
        rows = self._all("SELECT body FROM cache WHERE key=? AND at>?", key,
                         (now() - timedelta(days=max_days)).isoformat())
        return rows[0]["body"] if rows else None

    def cache_put(self, key: str, body: str) -> None:
        self._run("INSERT OR REPLACE INTO cache VALUES(?,?,?)", key, body, now().isoformat())

    def summary(self, person: str, talk: bool = True) -> str:
        """The memory as text for the prompt."""
        lines = [f"- [{f['id']}] {f['kind']}: {f['value']}" for f in self.facts(person)]
        out = ["What you know about them:", *(lines or ["- Nothing yet. This is someone new."])]
        visits = self.visits(person)
        plans = [v for v in visits if v["status"] == "planned"]
        been = [v for v in visits if v["status"] == "visited"]
        if plans:
            out.append("Places they said they'd go to, and you haven't heard back:")
            out += [f"- {v['name']}, {v['area']} ({ago(v['at'])})" for v in plans[:5]]
        if no := [v for v in visits if v["status"] == "turned down"]:
            out.append("Places they turned down: " + ", ".join(v["name"] for v in no[:15]))
        if been:
            out.append("Places they've been to:")
            for v in been[:40]:
                rating = f", rated {v['rating']}/5" if v["rating"] else ""
                note = f", said: {v['note']}" if v["note"] else ""
                out.append(f"- {v['name']}, {v['area']} [{v['cuisines']}] ({ago(v['at'])}{rating}{note})")
        recent = self.recent_talk(person) if talk else []
        if recent:
            out.append("The end of your last conversation:")
            out += [f"- {'Them' if t['who'] == 'them' else 'You'}: {t['text'][:300]}" for t in recent]
        return "\n".join(out)
