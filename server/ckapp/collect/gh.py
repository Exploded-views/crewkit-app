"""GitHub side of the collector: one GraphQL document per org, mapped to fold's PR dicts.

Only the orgs of non-walled, non-counts clients are queried (orgs_to_query). The token is read
from a file, sent only in the Authorization header, and never logged or put in an error.
"""
from __future__ import annotations

import datetime as _dt
from collections.abc import Callable

from .portfolio import Portfolio

URL = "https://api.github.com/graphql"
#: Days of merged pull requests to ask for.
MERGED_DAYS = 8

QUERY = """query($openQuery: String!, $mergedQuery: String!) {
  open: search(query: $openQuery, type: ISSUE, first: 100) {
    nodes { ... on PullRequest { ...PrFields } }
  }
  merged: search(query: $mergedQuery, type: ISSUE, first: 100) {
    nodes { ... on PullRequest { ...PrFields } }
  }
}

fragment PrFields on PullRequest {
  repository { nameWithOwner }
  number
  title
  body
  state
  createdAt
  mergedAt
  reviewRequests(first: 100) {
    nodes { requestedReviewer { ... on User { login } } }
  }
}
"""

#: transport(url, headers, body) -> response bytes
Transport = Callable[[str, dict, bytes], bytes]


class GhError(Exception):
    """A GitHub failure. The message is constant text: it never carries the token or a response."""


def read_token(path: str) -> str:
    """The token file's contents, stripped. Raises GhError when unreadable or empty."""
    raise NotImplementedError


def search_queries(org: str, now: _dt.datetime) -> tuple[str, str]:
    """(open_query, merged_query) search strings for an org.

    open:   "org:<org> is:pr is:open"
    merged: "org:<org> is:pr is:merged merged:>=<YYYY-MM-DD of now minus MERGED_DAYS days>"
    now is an aware UTC datetime.
    """
    raise NotImplementedError


def default_transport(url: str, headers: dict, body: bytes) -> bytes:
    """POST with urllib and return the response body. Not used by tests."""
    raise NotImplementedError


def fetch(org: str, token: str, transport: Transport, now: _dt.datetime) -> dict:
    """POST QUERY for one org through transport(URL, headers, body) and return the parsed response.

    headers carry Authorization "Bearer <token>", Content-Type "application/json" and a
    User-Agent. body is the JSON of {"query": QUERY, "variables": {"openQuery": ...,
    "mergedQuery": ...}} from search_queries. Any transport exception, unparseable response, or
    a response with a non-empty "errors" is raised as GhError (constant message, no chaining of
    the original exception text).
    """
    raise NotImplementedError


def to_prs(response: dict, owner_login: str) -> list[dict]:
    """Map a response (both aliases) to fold's pr dicts, sorted by (repo, number).

    Keys: repo, number, title, body ("" when null), state ("open" for OPEN, "merged" for MERGED;
    CLOSED and anything else is dropped), created_at, merged_at (None when null),
    review_requested (the requested reviewers' logins, in order; owner_login becomes "owner" and
    every other login, and any reviewer without a login, is dropped). A pull request found in
    both searches appears once. Raises GhError for a response with errors or without both aliases.
    """
    raise NotImplementedError


def orgs_to_query(portfolio: Portfolio) -> list[str]:
    """Sorted unique orgs of clients that are not walled and whose containment is not counts."""
    raise NotImplementedError
