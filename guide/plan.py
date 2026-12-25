"""Plans with several stops: which place from each stop's list goes best with the others."""

from __future__ import annotations

from itertools import product

from .places import km

LOOK_AT = 5  # only the best few of each stop. More adds little, and the number of combinations grows fast.
STEP_DOWN = 0.4  # km. Going one place down a stop's list is worth it only if it saves more than this
FAR = 4  # km between two stops. Past this, look again for something closer


def together(stops: list[list[dict]], chosen: dict[int, dict] | None = None) -> list[dict | None]:
    """One place for each stop: high on its own list, and a short way from the stop before. `chosen` holds stops they've settled."""
    chosen = chosen or {}
    choices = [[(0, chosen[i])] if i in chosen else list(enumerate(places[:LOOK_AT])) or [(0, None)] for i, places in enumerate(stops)]

    def cost(way) -> float:
        places = [p for _, p in way if p]
        twice = len(places) - len({p["id"] for p in places})
        return sum(rank for rank, _ in way) * STEP_DOWN + length(places) + 100 * twice

    return [p for _, p in min(product(*choices), key=cost)]


def length(places: list[dict | None]) -> float:
    """Kilometres from the first stop to the last, in straight lines."""
    at = [p["at"] for p in places if p]
    return sum(km(a, b) for a, b in zip(at, at[1:]))
