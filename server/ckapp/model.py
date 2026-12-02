"""Item record and containment projection (plan 3.1, Phase 1 subset)."""
from __future__ import annotations

from dataclasses import dataclass

CONTAINMENTS = ("open", "titles", "counts")


@dataclass(frozen=True)
class Item:
    """One unit of "something is waiting on the owner".

    id is "gh:<org>/<repo>#<n>" when GitHub has it, else "ob:<outbox-id>". Timestamps are UTC
    strings like 2026-12-02T12:00:00Z. kind is one of owner_ask, gate, land_ask, review,
    decision, blocked, info. class_ is D, G, G+ or None. state is open or closed.
    closed_by is owner, default, revoke, merged, superseded, done or None; closed_by_source is
    outbox, github or None. A closed_by of owner read from an outbox always has source outbox.
    """

    id: str
    client: str
    project: str | None
    kind: str
    class_: str | None
    title: str | None
    url: str | None
    sources: tuple[str, ...]
    needs_owner: bool
    opened_at: str
    waiting_since: str
    due: str | None
    state: str
    closed_at: str | None
    closed_by: str | None
    closed_by_source: str | None


def project(item: Item, containment: str) -> dict | None:
    """Project an item for a client whose containment ceiling is given.

    Returns the wire form (a dict whose keys match schemas/v1/item.json, with class_ written
    as "class" and sources as a list), or None when no per-item row may exist.

    * "open": every field; an unattributed item still has title None and url None.
    * "titles": as open but url is None.
    * "counts": None. Walled items appear only through count_rows.
    Any other containment raises ValueError. The item is never modified.
    """
    raise NotImplementedError


def count_rows(items: list[Item]) -> dict[str, int]:
    """Count open items that need the owner, per client codename.

    Closed items and items with needs_owner False are not counted. Clients with a zero count
    are omitted. Values are plain integers; no text from any item is carried.
    """
    raise NotImplementedError
