"""Client attribution for one parsed line.

Inputs are the line's own scope, to, by and via values, a lane map and the set of walled
clients. A file path is never an input. The body is never consulted.
"""
from __future__ import annotations

from .envelope import Line

UNATTRIBUTED = "unattributed"


def attribute(line: Line, lane_map: dict[str, str], walled: frozenset[str]) -> str:
    """Return the client codename for a line, or "unattributed".

    Each of scope, to, by and via that names a lane in lane_map maps to that lane's client.
    If any mapped client is in walled, a walled client wins (the lexicographically smallest
    when there are several). Otherwise the first mapped client in the order scope, to, by,
    via is returned. No match returns "unattributed".
    """
    mapped = []
    for value in (line.scope, line.to, line.by, line.via):
        if value is not None and value in lane_map:
            mapped.append(lane_map[value])
    hits = sorted(c for c in mapped if c in walled)
    if hits:
        return hits[0]
    if mapped:
        return mapped[0]
    return UNATTRIBUTED
