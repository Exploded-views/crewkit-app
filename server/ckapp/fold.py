"""Pure fold from outbox lines and pull requests to items (plan 3.1).

No file, clock, network or environment access. The caller supplies everything.
"""
from __future__ import annotations

import dataclasses
import re
from datetime import datetime, timedelta

from .attribution import UNATTRIBUTED, attribute
from .envelope import Line
from .model import Item

#: Login that stands for the owner in a pull request's requested reviewers.
OWNER_LOGIN = "owner"
#: The by value that marks a line as the owner's own.
OWNER = "owner"
#: Outbox name that is reserved for the owner; it is never a sender of any line.
RESERVED_OUTBOX = "owner"
#: Client for GitHub items that no outbox item attributes elsewhere.
DEFAULT_CLIENT = "ev"

_OPENERS = {"ask": "owner_ask", "task": "owner_ask", "blocked": "blocked"}
_LAND_ASK = "LAND ASK"
_LAND_TOKEN = re.compile(r"LAND ASK #([0-9]+)")
_SCOPE = re.compile(r"([^#]*)#([0-9]+)")
_LEAD = timedelta(minutes=15)
_FORMATS = ("%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    for fmt in _FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _norm(value: object) -> str | None:
    parsed = _parse_time(value)
    return None if parsed is None else parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _waiting_since(opened: str, due: str | None) -> str:
    if due is None:
        return opened
    lead = (_parse_time(due) - _LEAD).strftime("%Y-%m-%dT%H:%M:%SZ")
    return min(opened, lead)


def _counts(owner: str, line: Line) -> bool:
    return line.by is None or line.by == owner or line.by == OWNER or line.via == owner


_ID = re.compile(r"(.+)-[0-9]+")


def _prefix(ident: str) -> str | None:
    match = _ID.fullmatch(ident)
    return None if match is None else match.group(1)


def _prefix_owners(prefixes: dict[str, frozenset[str]]) -> dict[str, str | None]:
    """Map each listed prefix to its only outbox, or None when several list it."""
    seen: dict[str, set[str]] = {}
    for outbox, listed in prefixes.items():
        for prefix in listed:
            seen.setdefault(prefix, set()).add(outbox)
    return {p: (next(iter(o)) if len(o) == 1 else None) for p, o in seen.items()}


def _client(owner: str, line: Line, lane_map: dict[str, str], walled: frozenset[str]) -> str:
    """Attribute a line by its own tokens plus the outbox owner, which is always a token."""
    own = attribute(dataclasses.replace(line, scope=None, to=None, by=owner, via=None), lane_map, walled)
    got = attribute(line, lane_map, walled)
    found = [c for c in (got, own) if c != UNATTRIBUTED]
    hits = sorted(c for c in found if c in walled)
    if hits:
        return hits[0]
    return found[0] if found else UNATTRIBUTED


def _project_name(client: str, scope: str | None) -> str:
    match = _SCOPE.fullmatch(scope or "")
    repo = match.group(1).rpartition("/")[2] if match else ""
    return f"{client}/{repo or 'general'}"


def _candidates(prs: list[dict], number: int, repo: str | None) -> list[int]:
    hits = []
    for pos, pr in enumerate(prs):
        if pr["number"] != number:
            continue
        if repo is not None and repo not in (pr["repo"], pr["repo"].rpartition("/")[2]):
            continue
        hits.append(pos)
    return hits


def _find_pr(line: Line, prs: list[dict]) -> int | None:
    repo = None
    scope = _SCOPE.fullmatch(line.scope or "")
    if scope is not None:
        repo = scope.group(1) or None
        hits = _candidates(prs, int(scope.group(2)), repo)
        if len(hits) == 1:
            return hits[0]
    token = _LAND_TOKEN.search(line.body or "")
    if token is not None:
        number = int(token.group(1))
        hits = _candidates(prs, number, repo) or _candidates(prs, number, None)
        if len(hits) == 1:
            return hits[0]
    return None


def _gh_client(clients: list[str], walled: frozenset[str]) -> str:
    hits = sorted(c for c in clients if c in walled)
    if hits:
        return hits[0]
    for client in clients:
        if client != UNATTRIBUTED:
            return client
    return DEFAULT_CLIENT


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

    lines are (outbox_owner, Line) pairs; outbox_owner is the session that writes that outbox.
    The result does not depend on line order across outboxes. An outbox named "owner" is
    reserved: it never sends anything, and "owner" in prefixes or owner_relays is ignored.
    When several valid closers exist the precedence is revoke, then owner answer or ruling,
    then done; ties break on (rev, outbox name, line index within its outbox). prefixes maps each outbox owner
    to the id prefixes (text before the last "-<n>") it may use; owner_relays names outboxes
    whose session relays the owner's own answers. prs are recorded pull request dicts with keys repo, number, title,
    body, state (open or merged), created_at, merged_at, review_requested. first_seen maps an
    item id to its first-seen time. now and every output time are UTC; inputs may be
    "2026-12-02T12:00Z" or with seconds, outputs always carry seconds.

    Outbox rules:
    * Ids are bound by prefix, not arrival. An opener, a higher rev or a revoke counts only from
      the outbox that lists the id's prefix. A prefix listed for more than one outbox is owned
      by none (fail closed): nobody can open, revise or revoke ids under it. An outbox with no
      listed prefixes, an unknown outbox or an id without a "-<n>" tail opens nothing.
    * A line counts only if its by is the outbox owner, is "owner", or it carries via equal to
      the outbox owner; a missing by is the outbox owner. Other lines are ignored.
    * ask, task or blocked with needs=owner opens ob:<id>; the highest rev wins.
    * The item closes on a revoke from its sender, an answer or ruling with
      by=owner (closed_by owner, source outbox), or a done from its to. The sender of a line is
      its outbox owner, never its by. A revoke closes only from the bound outbox; a done only
      from the outbox of the item's to; an owner answer or ruling only from the bound outbox,
      the outbox of the item's to, or an owner_relays outbox. Each closer must name the item's
      highest rev. Otherwise a highest rev with needs=none closes it as superseded.
    * Other kinds never open or close anything.
    GitHub rules: an open or merged pull request with LAND ASK in title or body, or cited by an
    outbox land ask, is a land_ask; one with the owner among review_requested is a review;
    a merge closes it (closed_by merged, source github). An outbox item whose scope is
    <repo>#N, or whose body holds "LAND ASK #N", is merged into the matching gh item.
    waiting_since is min(first_seen, due minus 15 minutes). Client comes from attribute() over
    the line's tokens plus the outbox owner, which is always a token; gh items are ev unless a merged outbox item attributes elsewhere. Titles are raw bodies.
    """
    now_dt = _parse_time(now)
    if now_dt is None:
        raise ValueError("now is not a UTC time")
    now_out = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    # Ownership: an id is bound by its prefix to the one outbox that lists it, never by arrival.
    prefixes = {o: p for o, p in prefixes.items() if o != RESERVED_OUTBOX}
    relays = frozenset(owner_relays)
    prefix_owner = _prefix_owners(prefixes)

    def bound_to(ident: str) -> str | None:
        prefix = _prefix(ident)
        return None if prefix is None else prefix_owner.get(prefix)

    # Opening: the highest rev of each id wins; an id opens if any rev asked for the owner.
    chosen: dict[str, tuple[str, Line]] = {}
    opened: dict[str, bool] = {}
    for owner, line in lines:
        if line.kind not in _OPENERS or line.short or line.inverted:
            continue
        if not _counts(owner, line) or bound_to(line.id) != owner:
            continue
        if line.needs == "owner":
            opened[line.id] = True
        current = chosen.get(line.id)
        if current is None or line.rev > current[1].rev:
            chosen[line.id] = (owner, line)

    # Closing: collect every valid closer, then pick by fixed precedence (revoke, then owner,
    # then done). Ties break on the stable key (rev, outbox name, line index within its outbox),
    # so the result never depends on the order of outboxes or of lines across outboxes.
    rank = {"revoke": 0, "owner": 1, "done": 2}
    pos_in_outbox: dict[str, int] = {}
    best: dict[str, tuple[tuple[int, int, str, int], str]] = {}
    for owner, line in lines:
        idx = pos_in_outbox.get(owner, 0)
        pos_in_outbox[owner] = idx + 1
        if owner == RESERVED_OUTBOX or not _counts(owner, line):
            continue
        if line.kind in ("answer", "ruling"):
            if line.by != OWNER or line.re is None or line.inverted:
                continue
            target = line.re.partition("@")[0]
            how = "owner"
        elif line.kind in ("revoke", "done"):
            target = line.id
            how = line.kind
        else:
            continue
        if target not in opened:
            continue
        item_owner, item_line = chosen[target]
        if how == "owner":
            if line.re != f"{target}@{item_line.rev}":
                continue
        elif line.rev != item_line.rev:
            continue
        if how == "owner" and owner not in (item_owner, item_line.to) and owner not in relays:
            continue
        if how == "revoke" and owner != item_owner:
            continue
        if how == "done" and owner != item_line.to:
            continue
        key = (rank[how], line.rev, owner, idx)
        if target not in best or key < best[target][0]:
            best[target] = (key, how)
    closed = {target: how for target, (_, how) in best.items()}

    # Outbox items.
    obs = []
    for ident in opened:
        owner, line = chosen[ident]
        by = closed.get(ident)
        if by is None and line.needs != "owner":
            by = "superseded"
        kind = _OPENERS[line.kind]
        if kind == "owner_ask" and _LAND_TOKEN.search(line.body or ""):
            kind = "land_ask"
        gid = f"ob:{ident}"
        seen = _norm(first_seen.get(gid)) or now_out
        due = _norm(line.due)
        obs.append({
            "id": gid,
            "line": line,
            "by": by,
            "client": _client(owner, line, lane_map, walled),
            "kind": kind,
            "opened": seen,
            "due": due,
        })

    # GitHub items, with the outbox items that name them merged in.
    valid = [
        pr for pr in prs
        if isinstance(pr, dict) and pr.get("state") in ("open", "merged")
        and isinstance(pr.get("number"), int)
    ]
    merged_into: dict[int, list[dict]] = {}
    standalone = []
    for ob in obs:
        pos = _find_pr(ob["line"], valid) if ob["by"] is None else None
        if pos is None:
            standalone.append(ob)
        else:
            merged_into.setdefault(pos, []).append(ob)

    items: list[Item] = []
    for ob in standalone:
        line = ob["line"]
        closed_now = ob["by"] is not None
        items.append(Item(
            id=ob["id"],
            client=ob["client"],
            project=_project_name(ob["client"], line.scope),
            kind=ob["kind"],
            class_="G" if ob["kind"] == "land_ask" else None,
            title=line.body,
            url=None,
            sources=(ob["id"],),
            needs_owner=not closed_now,
            opened_at=ob["opened"],
            waiting_since=_waiting_since(ob["opened"], ob["due"]),
            due=ob["due"],
            state="closed" if closed_now else "open",
            closed_at=now_out if closed_now else None,
            closed_by=ob["by"],
            closed_by_source="outbox" if closed_now else None,
        ))

    for pos, pr in enumerate(valid):
        group = merged_into.get(pos, [])
        title = pr.get("title") or ""
        body = pr.get("body") or ""
        number = pr["number"]
        cited = any(str(number) in _LAND_TOKEN.findall(o["line"].body or "") for o in group)
        land = _LAND_ASK in title or _LAND_ASK in body or cited
        review = OWNER_LOGIN in (pr.get("review_requested") or [])
        if not (land or review or group):
            continue
        kind = "land_ask" if land else "review" if review else "owner_ask"
        repo = pr["repo"]
        gid = f"gh:{repo}#{number}"
        client = _gh_client([o["client"] for o in group], walled)
        dues = [o["due"] for o in group if o["due"] is not None]
        due = min(dues) if dues else None
        opened = _norm(first_seen.get(gid)) or _norm(pr.get("created_at")) or now_out
        merged = pr["state"] == "merged"
        items.append(Item(
            id=gid,
            client=client,
            project=f"{client}/{repo.rpartition('/')[2]}",
            kind=kind,
            class_="G" if kind == "land_ask" else None,
            title=pr.get("title"),
            url=f"https://github.com/{repo}/pull/{number}",
            sources=(gid, *(o["id"] for o in group)),
            needs_owner=not merged,
            opened_at=opened,
            waiting_since=_waiting_since(opened, due),
            due=due,
            state="closed" if merged else "open",
            closed_at=(_norm(pr.get("merged_at")) or now_out) if merged else None,
            closed_by="merged" if merged else None,
            closed_by_source="github" if merged else None,
        ))

    items.sort(key=lambda item: (item.waiting_since, item.id))
    return items
