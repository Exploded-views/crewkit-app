"""Containment walls: effective levels and the last-line scope check on response bodies."""
from __future__ import annotations

from . import contract
from .auth import Grant
from .config import RESERVED_CLIENT, Config

# typed = counts = 0 < titles = 1 < open = 2
RANK = {"typed": 0, "counts": 0, "titles": 1, "open": 2}
LEVEL_OF_RANK = {0: "counts", 1: "titles", 2: "open"}
ITEM_KEYS = frozenset(contract.load_schema("item")["properties"])
ENTRY_KEYS = {
    "counts": frozenset({"client", "open"}),
    "blocked": frozenset({"client", "items"}),
    "sources": frozenset({"source", "collected_at", "stale"}),
}


class WallBreach(Exception):
    """A response body would cross a wall. The message never carries data."""


def effective(client_level: str, ceiling: str | None) -> str:
    """The lower of the client's level and the token's ceiling; a tie at rank 0 is "counts".

    A missing ceiling (None) fails closed to "counts". In Phase 1 "typed" yields counts only.
    """
    if ceiling is None:
        return "counts"
    return LEVEL_OF_RANK[min(RANK[client_level], RANK[ceiling])]


def level_for(grant: Grant, config: Config, client: str) -> str:
    """effective(config.clients[client], grant.max_containment.get(client))."""
    return effective(config.clients[client], grant.max_containment.get(client))


def visible_clients(grant: Grant, config: Config) -> frozenset:
    """(all configured clients if grant.fleet else grant.read) intersected with configured."""
    configured = frozenset(config.clients)
    return configured & (configured if grant.fleet else frozenset(grant.read))


def project_row(row: dict, level: str) -> dict:
    """A copy of an item row as it may leave the server at level "open" or "titles".

    An unattributed row loses title, url and project; a titles row loses its url. Any other
    level raises WallBreach, because no per-item row may exist there.
    """
    if level not in ("open", "titles"):
        raise WallBreach("no row at this level")
    out = dict(row)
    if out["client"] == RESERVED_CLIENT:
        out.update(title=None, url=None, project=None)
    if level == "titles":
        out["url"] = None
    return out


def _fail() -> None:
    raise WallBreach("response crosses a wall")


def _check_row(row: dict, grant: Grant, config: Config, visible: frozenset) -> None:
    if set(row) - ITEM_KEYS or row["client"] not in visible:
        _fail()
    level = level_for(grant, config, row["client"])
    if level == "counts" or (level == "titles" and row["url"] is not None):
        _fail()
    if row["client"] == RESERVED_CLIENT and any(row[k] is not None for k in ("title", "url", "project")):
        _fail()


def _check_entry(entry: dict, kind: str, visible: frozenset) -> None:
    if set(entry) - ENTRY_KEYS[kind]:
        _fail()
    client = entry["source"].partition("/")[0] if kind == "sources" else entry["client"]
    if client not in visible:
        _fail()


def _scan(body: dict, grant: Grant, config: Config) -> None:
    visible = visible_clients(grant, config)
    for row in (*body.get("needs", ()), *body.get("items", ())):
        _check_row(row, grant, config, visible)
    for kind in ENTRY_KEYS:
        for entry in body.get(kind, ()):
            _check_entry(entry, kind, visible)
    if any(client not in visible for client in body.get("clients", ())):
        _fail()
    if body.get("landed_today"):
        _fail()  # no scoped shape exists for landed entries yet


def assert_scoped(body: dict, grant: Grant, config: Config) -> None:
    """Walk every item row (body["needs"] or body["items"]) and every counts, blocked,
    sources ("<client>/<source>") and clients entry; raise WallBreach when a row's client is
    not visible, a row exists for a client whose effective level is counts, a titles-level
    row has a url, an unattributed row has a title, url or project, or any key is outside
    the schema, or landed_today is not empty (Phase 1 serves none). A body that cannot be walked also raises WallBreach. Returns None for a
    clean body.
    """
    try:
        _scan(body, grant, config)
    except WallBreach:
        raise
    except (KeyError, TypeError, AttributeError, ValueError):
        _fail()
