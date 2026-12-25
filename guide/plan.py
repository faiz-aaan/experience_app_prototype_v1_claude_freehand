"""Plans with several stops: which place from each stop's list goes best with the others."""

from __future__ import annotations

from .places import km

LOOK_AT = 5  # only the best few of each stop. More adds little
MOST = 8  # stops in one plan
KEEP = 500  # half-built plans to carry on with. Up to four stops, that is almost every combination
STEP_DOWN = 0.4  # km. Going one place down a stop's list is worth it only if it saves more than this
FAR = 4  # km between two stops. Past this, look again for something closer


def together(stops: list[list[dict]], chosen: dict[int, dict] | None = None, areas: dict[int, list[float]] | None = None) -> list[dict | None]:
    """One place for each stop: high on its own list, and a short way from the stop before.

    `chosen` holds stops they've settled. `areas` holds stops that must be in a part of the city of their own. Those stay
    close to that point, and the way to and from them doesn't count, because it's what they asked for."""
    chosen, areas = chosen or {}, areas or {}
    ways: list[tuple[float, list]] = [(0, [])]
    for i, places in enumerate(stops):
        choices = [(0, chosen[i])] if i in chosen else list(enumerate(places[:LOOK_AT])) or [(0, None)]
        longer = []
        for cost, way in ways:
            last = next((n for n in reversed(range(i)) if way[n]), None)
            for rank, p in choices:
                more = rank * STEP_DOWN
                if p and i in areas:
                    more += km(areas[i], p["at"])
                elif p and last is not None and last not in areas:
                    more += km(way[last]["at"], p["at"])
                if p and any(q and q["id"] == p["id"] for q in way):
                    more += 100
                longer.append((cost + more, [*way, p]))
        ways = sorted(longer, key=lambda w: w[0])[:KEEP]
    return ways[0][1]


def length(places: list[dict | None]) -> float:
    """Kilometres from the first stop to the last, in straight lines."""
    at = [p["at"] for p in places if p]
    return sum(km(a, b) for a, b in zip(at, at[1:]))
