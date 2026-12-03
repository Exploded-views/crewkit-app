"""Containment walls: effective levels and the last-line scope check on response bodies."""
from __future__ import annotations

from .auth import Grant
from .config import Config

# typed = counts = 0 < titles = 1 < open = 2
RANK = {"typed": 0, "counts": 0, "titles": 1, "open": 2}


class WallBreach(Exception):
    """A response body would cross a wall. The message never carries data."""


def effective(client_level: str, ceiling: str | None) -> str:
    """The lower of the client's level and the token's ceiling; a tie at rank 0 is "counts".

    A missing ceiling (None) fails closed to "counts". In Phase 1 "typed" yields counts only.
    """
    raise NotImplementedError


def level_for(grant: Grant, config: Config, client: str) -> str:
    """effective(config.clients[client], grant.max_containment.get(client))."""
    raise NotImplementedError


def visible_clients(grant: Grant, config: Config) -> frozenset:
    """(all configured clients if grant.fleet else grant.read) intersected with configured."""
    raise NotImplementedError


def assert_scoped(body: dict, grant: Grant, config: Config) -> None:
    """Walk every item row (body["needs"] or body["items"]) and every counts, blocked,
    sources ("<client>/<source>") and clients entry; raise WallBreach when a row's client is
    not visible, a row exists for a client whose effective level is counts, a titles-level
    row has a url, an unattributed row has a title, url or project, or any key is outside
    the schema. Returns None for a clean body.
    """
    raise NotImplementedError
