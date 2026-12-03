"""Shared helpers for the P1.3 collector tests. Codenames only; no network; tokens generated."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import helpers as H
    from . import helpers_api as A
except ImportError:
    import helpers as H
    import helpers_api as A

from ckapp import envelope, fold
from ckapp.collect import gh, outbox

CREW = H.FIXTURES / "crew"
GH_FIXTURE = H.FIXTURES / "gh" / "example-org.json"
GOLDEN_FEEDS = H.FIXTURES / "golden" / "feeds.json"
NOW_DT = A.NOW_DT
NOW_S = A.NOW_S
OWNER_LOGIN = "example-owner"
INGEST_URL = "http://127.0.0.1:8787/api/v1/ingest"
CLIENTS = A.ALL_CLIENTS  # client-a, client-b, ev, unattributed

# When each item was first seen, as the fold golden wants it. gh ids not listed here fall back
# to the pull request's created_at.
FIRST_SEEN = {
    "ob:el-101": "2026-12-01T09:30:00Z",
    "ob:el-102": "2026-12-01T10:00:00Z",
    "gh:example-org/crewkit-app#12": "2026-12-01T21:00:00Z",
    "ob:em-101": "2026-12-02T09:00:00Z",
    "ob:hx-101": "2026-12-01T09:20:00Z",
    "ob:hx-102": "2026-12-01T12:10:00Z",
    "ob:hx-103": "2026-12-02T08:05:00Z",
    "ob:hx-105": "2026-12-02T10:05:00Z",
    "ob:ca-101": "2026-12-02T07:30:00Z",
    "ob:ca-102": "2026-12-02T08:00:00Z",
}
# Standalone outbox items in the fixture tree (el-103 is merged into its pull request).
OB_IDS = ("ob:el-101", "ob:el-102", "ob:em-101", "ob:hx-101", "ob:hx-102", "ob:hx-103",
          "ob:hx-105", "ob:ca-101", "ob:ca-102")
# Expected (items in the feed, open count) per client for the fixture tree.
SHAPE = {"ev": (7, 5), "client-a": (0, 2), "client-b": (0, 1), "unattributed": (1, 1)}
# Outbox owner -> the crew dir its outbox lives in (portfolio [outboxes.owners]).
OWNERS = {"ca-lane-1": "ca", "ev-lane-1": "ev", "ev-lane-2": "ev", "hub-1": "hub"}
OUTBOX_OWNERS = ("ca-lane-1", "ev-lane-1", "ev-lane-2", "hub-1")
# Non-blank lines per outbox, and how many of them parse (one fixture line is malformed).
LINE_TOTALS = {"ca-lane-1": 3, "ev-lane-1": 5, "ev-lane-2": 1, "hub-1": 5}
VALID_TOTALS = {"ca-lane-1": 3, "ev-lane-1": 4, "ev-lane-2": 1, "hub-1": 5}


class NetworkAttempt(BaseException):
    """Raised by the socket patch. A BaseException so no collector code can swallow it."""


def block_network(case: unittest.TestCase) -> None:
    """Make every socket.socket(...) and socket.create_connection(...) raise NetworkAttempt."""
    for name in ("socket.socket", "socket.create_connection"):
        patcher = mock.patch(name, side_effect=NetworkAttempt(name))
        patcher.start()
        case.addCleanup(patcher.stop)


def _scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_scalar(v) for v in value) + "]"
    raise TypeError(type(value))


def dump_toml(doc: dict, path: tuple = ()) -> str:
    """A tiny TOML writer: scalars and lists, nested tables, every key quoted."""
    plain = [(k, v) for k, v in doc.items() if not isinstance(v, dict)]
    tables = [(k, v) for k, v in doc.items() if isinstance(v, dict)]
    out = []
    if path:
        out.append("[" + ".".join(json.dumps(p) for p in path) + "]")
    out += [f"{json.dumps(k)} = {_scalar(v)}" for k, v in plain]
    text = "\n".join(out) + "\n"
    for key, table in tables:
        text += "\n" + dump_toml(table, path + (key,))
    return text


def portfolio_doc(root, state, gh_token, ingest_token, url: str = INGEST_URL) -> dict:
    """The fixture portfolio as a dict (see portfolio.example.toml for the shape)."""
    return {
        "clients": {
            "ev": {"containment": "open", "orgs": ["example-org"]},
            "client-a": {"walled": True, "containment": "counts"},
            "client-b": {"walled": True, "containment": "counts"},
        },
        "lanes": dict(H.LANE_MAP),
        "outboxes": {
            "root": str(root),
            "owner_relays": sorted(H.OWNER_RELAYS),
            "owners": dict(OWNERS),
            "prefixes": {owner: sorted(p) for owner, p in H.PREFIXES.items()},
        },
        "gh": {"owner_login": OWNER_LOGIN, "token_path": str(gh_token)},
        "ingest": {"url": url, "token_path": str(ingest_token)},
        "state": {"dir": str(state)},
    }


def write_portfolio(path, doc: dict) -> str:
    Path(path).write_text(dump_toml(doc), encoding="utf-8")
    return str(path)


def gh_response() -> dict:
    return json.loads(GH_FIXTURE.read_text(encoding="utf-8"))


def fixture_prs() -> list[dict]:
    return gh.to_prs(gh_response(), OWNER_LOGIN)


def fold_tree(root, port, first_seen=None, prs=None):
    """Read every outbox under root from offset 0 and fold with the recorded pull requests."""
    lines = []
    for owner, path in outbox.scan(str(root), OWNERS)[0]:
        got, _, _ = outbox.read_new(str(root), os.path.relpath(path, str(root)), None)
        for text in got:
            parsed = envelope.parse(text)
            if parsed is not None:
                lines.append((owner, parsed))
    return fold.fold(lines, fixture_prs() if prs is None else prs,
                     dict(FIRST_SEEN if first_seen is None else first_seen), H.NOW, port.lanes,
                     port.walled, port.prefixes, port.owner_relays)


def cache_name(path, root) -> str:
    """The per-outbox state file name for an outbox file: sha256 of its path relative to root, .json."""
    digest = hashlib.sha256(os.path.relpath(path, str(root)).encode("utf-8")).hexdigest()
    return digest + ".json"


def fd_count() -> int:
    """How many fds this process holds open (listing /dev/fd opens one itself, evenly each time)."""
    return len(os.listdir("/dev/fd"))


def tree_state(root) -> dict:
    """Every dir (mtime, entries) and file (mtime, bytes) under root, for before/after checks."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        out[dirpath] = ("dir", os.stat(dirpath).st_mtime_ns, sorted(dirnames + filenames))
        for name in filenames:
            path = os.path.join(dirpath, name)
            out[path] = ("file", os.stat(path).st_mtime_ns, Path(path).read_bytes())
    return out


class CollectCase(unittest.TestCase):
    """A temp dir, and the network blocked for the whole test."""

    def setUp(self):
        block_network(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def crew(self) -> Path:
        """A fresh copy of the fixture crew tree, so mtimes and bytes start clean."""
        dest = self.tmp / "crew"
        shutil.copytree(CREW, dest)
        return dest
