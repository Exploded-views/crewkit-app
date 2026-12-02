"""Pure fold from outbox lines and pull requests to items (plan 3.1).

No file, clock, network or environment access. The caller supplies everything.
"""
from __future__ import annotations

from .attribution import attribute  # noqa: F401  (used by the real implementation)
from .envelope import Line
from .model import Item

#: Login that stands for the owner in a pull request's requested reviewers.
OWNER_LOGIN = "owner"


def fold(
    lines: list[tuple[str, Line]],
    prs: list[dict],
    first_seen: dict[str, str],
    now: str,
    lane_map: dict[str, str],
    walled: frozenset[str],
    prefixes: dict[str, frozenset[str]],
    owner_relays: frozenset[str],
) -> list[Item]:
    """Fold outbox lines and pull requests into items, oldest waiting first.

    lines are (outbox_owner, Line) pairs in file order; outbox_owner is the session that
    writes that outbox. prs are recorded pull request dicts with keys repo, number, title,
    body, state (open or merged), created_at, merged_at, review_requested. first_seen maps an
    item id to its first-seen time. now and every output time are UTC; inputs may be
    "2026-12-02T12:00Z" or with seconds, outputs always carry seconds.

    Outbox rules:
    * A line counts only if its by is the outbox owner, is "owner", or it carries via equal to
      the outbox owner; a missing by is the outbox owner. Other lines are ignored.
    * ask, task or blocked with needs=owner opens ob:<id>; the highest rev wins.
    * The item closes on, in input order, a revoke from its sender, an answer or ruling with
      by=owner (closed_by owner, source outbox), or a done from its to. Each closer must name
      the item's highest rev. Otherwise a highest rev with needs=none closes it as superseded.
    * Other kinds never open or close anything.
    GitHub rules: an open or merged pull request with LAND ASK in title or body, or cited by an
    outbox land ask, is a land_ask; one with the owner among review_requested is a review;
    a merge closes it (closed_by merged, source github). An outbox item whose scope is
    <repo>#N, or whose body holds "LAND ASK #N", is merged into the matching gh item.
    waiting_since is min(first_seen, due minus 15 minutes). Client comes from attribute();
    gh items are ev unless a merged outbox item attributes elsewhere. Titles are raw bodies.
    """
    raise NotImplementedError
