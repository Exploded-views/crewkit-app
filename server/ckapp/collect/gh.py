"""GitHub side of the collector: one GraphQL document per org, mapped to fold's PR dicts.

Only the orgs of the default client (fold.DEFAULT_CLIENT) are queried (orgs_to_query). Each
search asks for one page of 100; a search that matches more is an error, never a silent cut. The
token is sent only in the Authorization header, never follows a redirect, and is never logged or
put in an error.
"""
from __future__ import annotations

import datetime as _dt
import json
import urllib.error
import urllib.request
from collections.abc import Callable

from .. import fold
from .portfolio import Portfolio

URL = "https://api.github.com/graphql"
#: Days of merged pull requests to ask for.
MERGED_DAYS = 8
USER_AGENT = "crewkit-collector"
#: Results one search returns (first: 100 in QUERY); more matches than this is an error.
PAGE_SIZE = 100
_STATES = {"OPEN": "open", "MERGED": "merged"}

QUERY = """query($openQuery: String!, $mergedQuery: String!) {
  open: search(query: $openQuery, type: ISSUE, first: 100) {
    issueCount
    nodes { ... on PullRequest { ...PrFields } }
  }
  merged: search(query: $mergedQuery, type: ISSUE, first: 100) {
    issueCount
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


def search_queries(org: str, now: _dt.datetime) -> tuple[str, str]:
    """(open_query, merged_query) search strings for an org.

    open:   "org:<org> is:pr is:open"
    merged: "org:<org> is:pr is:merged merged:>=<YYYY-MM-DD of now minus MERGED_DAYS days>"
    now is an aware UTC datetime.
    """
    since = (now - _dt.timedelta(days=MERGED_DAYS)).strftime("%Y-%m-%d")
    return f"org:{org} is:pr is:open", f"org:{org} is:pr is:merged merged:>={since}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so a token never travels to a host the caller did not name."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


#: The urllib opener for every request that carries a token.
OPENER = urllib.request.build_opener(_NoRedirect)


def default_transport(url: str, headers: dict, body: bytes) -> bytes:
    """POST with urllib (no redirects followed) and return the response body. Not used by tests."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with OPENER.open(request, timeout=30) as response:
        return response.read()


def fetch(org: str, token: str, transport: Transport, now: _dt.datetime) -> dict:
    """POST QUERY for one org through transport(URL, headers, body) and return the parsed response.

    headers carry Authorization "Bearer <token>", Content-Type "application/json" and a
    User-Agent. body is the JSON of {"query": QUERY, "variables": {"openQuery": ...,
    "mergedQuery": ...}} from search_queries. Any transport exception, unparseable response, or
    a response with a non-empty "errors", or a search that matches more than PAGE_SIZE pull
    requests, is raised as GhError (constant message, no chaining of the original exception text).
    """
    open_query, merged_query = search_queries(org, now)
    body = json.dumps({"query": QUERY, "variables": {"openQuery": open_query, "mergedQuery": merged_query}})
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    try:
        response = json.loads(transport(URL, headers, body.encode("utf-8")))
    except Exception:
        raise GhError("github request failed") from None
    if not isinstance(response, dict) or response.get("errors"):
        raise GhError("github returned an error")
    if _over_one_page(response):
        raise GhError("github returned more results than one page")
    return response


def _over_one_page(response: dict) -> bool:
    """True when either search reports more than PAGE_SIZE results.

    A missing or non-integer issueCount raises GhError, so a changed response never skips the cap.
    """
    try:
        counts = [response["data"][alias]["issueCount"] for alias in ("open", "merged")]
    except (KeyError, TypeError):
        raise GhError("unexpected github response") from None
    if not all(type(count) is int for count in counts):
        raise GhError("unexpected github response")
    return any(count > PAGE_SIZE for count in counts)


def to_prs(response: dict, owner_login: str) -> list[dict]:
    """Map a response (both aliases) to fold's pr dicts, sorted by (repo, number).

    Keys: repo, number, title, body ("" when null), state ("open" for OPEN, "merged" for MERGED;
    CLOSED and anything else is dropped), created_at, merged_at (None when null),
    review_requested (the requested reviewers' logins, in order; owner_login becomes "owner" and
    every other login, and any reviewer without a login, is dropped). A pull request found in
    both searches appears once. Raises GhError for a response with errors or without both aliases.
    """
    if response.get("errors"):
        raise GhError("github returned an error")
    try:
        data = response["data"]
        nodes = [*data["open"]["nodes"], *data["merged"]["nodes"]]
        prs = [pr for pr in (_pr(node, owner_login) for node in nodes) if pr is not None]
    except (KeyError, TypeError, AttributeError):
        raise GhError("unexpected github response") from None
    unique = {(pr["repo"], pr["number"]): pr for pr in prs}
    return [unique[key] for key in sorted(unique)]


def _pr(node: dict, owner_login: str) -> dict | None:
    state = _STATES.get(node["state"])
    if state is None:
        return None
    return {
        "repo": node["repository"]["nameWithOwner"],
        "number": node["number"],
        "title": node["title"],
        "body": node["body"] or "",
        "state": state,
        "created_at": node["createdAt"],
        "merged_at": node["mergedAt"],
        "review_requested": _reviewers(node["reviewRequests"]["nodes"], owner_login),
    }


def _reviewers(requests: list[dict], owner_login: str) -> list[str]:
    """One "owner" per request naming owner_login (case-insensitive); every other reviewer is dropped."""
    owner = owner_login.casefold()
    logins = ((request["requestedReviewer"] or {}).get("login") or "" for request in requests)
    return ["owner" for login in logins if login.casefold() == owner]


def orgs_to_query(portfolio: Portfolio) -> list[str]:
    """Sorted unique orgs of the default client; [] when it is not configured.

    portfolio.load refuses orgs on any other client, so this is every org there is.
    """
    client = portfolio.clients.get(fold.DEFAULT_CLIENT)
    return sorted(set(client.orgs)) if client else []
