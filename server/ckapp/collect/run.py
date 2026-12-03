"""The collector CLI: python3 -m ckapp.collect.run --portfolio PATH [--dry-run].

Steps: load the portfolio; for each outbox (outbox.scan) read the new lines, append the
valid ones to the cache (dropping the cache first when read_new reports a reset); parse the
cached lines; fetch GitHub per org in gh.orgs_to_query; add every new item id to first_seen (value is
now); fold; feeds.build; POST each feed to <ingest.url>?client=<client> with the ingest token
as a Bearer header and Content-Type application/json; a redirect is never followed (it counts as
a failure). 204 is ok, 409 is stale (logged, not a failure), anything else is a failure. Any
other failure before the POSTs (portfolio, token, GitHub, feed, state) aborts before any POST,
and nothing but its exception type name is logged. Exit code 0 when every POST was 204 or 409, else 1;
argparse errors exit 2.

Log lines (the log callable, default stderr) carry codenames, statuses and counts only:
"post client=<codename> status=<int> items=<n> open=<n>", with " stale" appended for 409;
"skipped duplicate_owners=<n>" when outboxes were skipped for sharing an owner name (n > 0);
"abort error=<TypeName>". Never titles, bodies, org names, paths of outbox files or tokens.

--dry-run does the same reading and folding but writes nothing (not even the state dir) and
posts nothing; it prints one JSON object on stdout:
{"<client>": {"items": n, "open": n}, ...}.

Modules are used through their module names (gh.fetch, feeds.build, ...) so tests can patch them.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone

from .. import envelope, fold, stamps
from . import feeds, gh, outbox, portfolio, tokens
from .state import State

#: Statuses that are not a failure: stored, or stale (an older seq than the hub already holds).
STORED = 204
STALE = 409


def main(
    argv: list[str] | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
    gh_transport: Callable[[str, dict, bytes], bytes] | None = None,
    post: Callable[[str, dict, bytes], int] | None = None,
    stdout=None,
    log: Callable[[str], None] | None = None,
) -> int:
    """Run the collector once and return the exit code.

    clock() returns the aware UTC "now" (default: the real clock). gh_transport is gh's
    transport (default gh.default_transport). post(url, headers, body) returns the HTTP status
    int (default: a urllib POST). stdout is a text file (default sys.stdout). log receives one
    str per line (default: write to stderr).
    """
    args = _parser().parse_args(argv)
    log = log or _log_stderr
    stdout = stdout or sys.stdout
    now = (clock or _utc_now)()
    try:
        port = portfolio.load(args.portfolio)
        token = None if args.dry_run else tokens.read_token(port.ingest_token_path)
        built = _build(port, now, gh_transport or gh.default_transport, args.dry_run, log)
    except Exception as err:
        log(f"abort error={type(err).__name__}")
        return 1
    if args.dry_run:
        stdout.write(json.dumps({client: _shape(feed) for client, feed in built.items()}, sort_keys=True) + "\n")
        return 0
    results = [_post(client, feed, port.ingest_url, token, post or _http_post, log)
               for client, feed in built.items()]
    return 0 if all(results) else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m ckapp.collect.run")
    parser.add_argument("--portfolio", required=True, help="path of the portfolio TOML file")
    parser.add_argument("--dry-run", action="store_true", help="print per-client counts; write and post nothing")
    return parser


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _log_stderr(line: str) -> None:
    print(line, file=sys.stderr)


def _build(port: portfolio.Portfolio, now: datetime, transport: Callable, dry_run: bool,
           log: Callable[[str], None]) -> dict[str, dict]:
    """Read the outboxes and GitHub, fold, and build every feed. Writes state unless dry_run."""
    state = State(port.state_dir, port.outbox_root, readonly=dry_run)
    lines = _read_outboxes(state, port.outbox_root, dry_run, log)
    prs = _fetch_prs(port, transport, now)
    first_seen = state.first_seen()
    items = fold.fold(lines, prs, dict(first_seen), stamps.format_utc(now), port.lanes, port.walled,
                      port.prefixes, port.owner_relays)
    if not dry_run:
        _remember(state, first_seen, items)
    return feeds.build(items, port, now)


def _read_outboxes(state: State, root: str, dry_run: bool,
                   log: Callable[[str], None]) -> list[tuple[str, envelope.Line]]:
    """Every cached and newly read valid line, as (outbox owner, Line).

    Every outbox is read before anything is written, so a failure part way (UnsafeOutbox, say)
    leaves the caches and cursors as they were. Then, unless dry_run, the caches and the cursors
    are saved. An outbox with no saved cursor, or one that was reset, is read from the start and
    its cache is rebuilt, so a lost cursor file never duplicates cached lines.
    """
    found, duplicates = outbox.scan(root)
    if duplicates:
        log(f"skipped duplicate_owners={duplicates}")
    cursors = state.cursors()
    reads = [_read_one(state, root, owner, path, cursors) for owner, path in found]
    if not dry_run:
        for _, key, restart, fresh, _ in reads:
            if restart:
                state.drop_lines(key)
            state.append_lines(key, fresh)
        state.save_cursors(cursors)
    return [(owner, envelope.parse(text)) for owner, _, _, fresh, kept in reads for text in kept + fresh]


def _read_one(state: State, root: str, owner: str, path: str, cursors: dict) -> tuple:
    """(owner, cache key, restart, fresh valid lines, kept cached lines) for one outbox.

    The cache key is the sha256 of the outbox path relative to the root, so two outboxes never
    share one. cursors is updated in place; nothing is written here.
    """
    key = hashlib.sha256(os.path.relpath(path, root).encode("utf-8")).hexdigest()
    cursor = cursors.get(path)
    new, cursors[path], reset = outbox.read_new(path, cursor)
    restart = reset or cursor is None
    fresh = [text for text in new if envelope.parse(text) is not None]
    return owner, key, restart, fresh, ([] if restart else state.lines(key))


def _fetch_prs(port: portfolio.Portfolio, transport: Callable, now: datetime) -> list[dict]:
    orgs = gh.orgs_to_query(port)
    if not orgs:
        return []
    token = tokens.read_token(port.gh_token_path)
    prs = []
    for org in orgs:
        prs += gh.to_prs(gh.fetch(org, token, transport, now), port.gh_owner_login)
    return prs


def _remember(state: State, first_seen: dict[str, str], items: list) -> None:
    """Record when each new item first appeared (its folded opened_at: now for an outbox item)."""
    fresh = {item.id: item.opened_at for item in items if item.id not in first_seen}
    if fresh:
        state.save_first_seen({**first_seen, **fresh})


def _shape(feed: dict) -> dict[str, int]:
    return {"items": len(feed["items"]), "open": feed["counts"][0]["open"]}


def _post(client: str, feed: dict, url: str, token: str, post: Callable, log: Callable[[str], None]) -> bool:
    """POST one feed and log the outcome; True when it was stored or stale."""
    target = f"{url}?{urllib.parse.urlencode({'client': client})}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        status = post(target, headers, json.dumps(feed).encode("utf-8"))
    except (OSError, http.client.HTTPException) as err:
        log(f"post client={client} failed error={type(err).__name__}")
        return False
    shape = _shape(feed)
    stale = " stale" if status == STALE else ""
    log(f"post client={client} status={status} items={shape['items']} open={shape['open']}{stale}")
    return status in (STORED, STALE)


def _http_post(url: str, headers: dict, body: bytes) -> int:
    """POST with urllib, following no redirect, and return the HTTP status, including the error statuses."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with gh.OPENER.open(request, timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as err:
        with err:
            return err.code


if __name__ == "__main__":
    raise SystemExit(main())
