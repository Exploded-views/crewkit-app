"""The collector CLI: python3 -m ckapp.collect.run --portfolio PATH [--dry-run].

Steps: load the portfolio; for each outbox (outbox.discover) read the new lines, append the
valid ones to the cache (dropping the cache first when outbox.is_reset); parse the cached
lines; fetch GitHub per org in gh.orgs_to_query; add every new item id to first_seen (value is
now); fold; feeds.build; POST each feed to <ingest.url>?client=<client> with the ingest token
as a Bearer header and Content-Type application/json. 204 is ok, 409 is stale (logged, not a
failure), anything else is a failure. A GitHub or portfolio failure, or a feed that fails
feeds.build, aborts before any POST. Exit code 0 when every POST was 204 or 409, else 1;
argparse errors exit 2.

Log lines (the log callable, default stderr) carry codenames, statuses and counts only:
"post client=<codename> status=<int> items=<n> open=<n>", with " stale" appended for 409.
Never titles, bodies, org names, paths of outbox files or tokens.

--dry-run does the same reading and folding but writes nothing (not even the state dir) and
posts nothing; it prints one JSON object on stdout:
{"<client>": {"items": n, "open": n}, ...}.

Modules are used through their module names (gh.fetch, feeds.build, ...) so tests can patch them.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import datetime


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
    raise NotImplementedError


if __name__ == "__main__":
    raise SystemExit(main())
