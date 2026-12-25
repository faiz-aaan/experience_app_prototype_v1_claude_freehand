"""A record of what the guide does for one reply, step by step, for the "How it thinks" panel.

The agent thread writes it while the page reads it. Everything in a step is plain data, and every number is one the
app really used. It lives in memory only, and it is never sent to the AI.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager


def _plain(value):
    """A copy that can't change later, and that the page can read."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


class Step:
    def __init__(self, trace: Trace, kind: str, info: dict):
        self._trace = trace
        self.row = {"id": len(trace._steps), "kind": kind, "start": trace.now(), "end": None, "state": "live", **_plain(info)}

    def set(self, **info) -> None:
        info = _plain(info)
        with self._trace._lock:
            self.row.update(info)

    def add(self, name: str, text: str) -> None:
        """Add to a text that is still being written."""
        with self._trace._lock:
            self.row[name] = self.row.get(name, "") + text

    def end(self, state: str = "done") -> None:
        with self._trace._lock:
            if self.row["end"] is None:
                self.row.update(end=self._trace.now(), state=state)


class Trace:
    def __init__(self, number: int):
        self.number = number
        self._began = time.monotonic()
        self._lock = threading.RLock()
        self._steps: list[Step] = []
        self._end: dict = {}

    def now(self) -> float:
        return round(time.monotonic() - self._began, 2)

    @contextmanager
    def step(self, kind: str, **info):
        with self._lock:
            step = Step(self, kind, info)
            self._steps.append(step)
        try:
            yield step
        except BaseException as e:
            step.set(problem=type(e).__name__)
            step.end("failed")
            raise
        step.end()

    def finish(self, **info) -> None:
        """The reply is complete."""
        with self._lock:
            for s in self._steps:
                s.end("stopped")
            self._end = {"seconds": self.now(), **_plain(info)}

    def snapshot(self) -> dict:
        with self._lock:
            return {"number": self.number, "now": self.now(), "done": bool(self._end), **self._end,
                    "steps": [dict(s.row) for s in self._steps]}
