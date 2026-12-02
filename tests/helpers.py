"""Shared test helpers: path setup, fixture loading, small builders."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from ckapp import envelope  # noqa: E402
from ckapp.envelope import Line  # noqa: E402
from ckapp.model import Item  # noqa: E402

NOW = "2026-12-02T12:00Z"
NOW_OUT = "2026-12-02T12:00:00Z"

LANE_MAP = {
    "ev-lane-1": "ev",
    "ev-lane-2": "ev",
    "ca-lane-1": "client-a",
    "cb-lane-1": "client-b",
}
WALLED = frozenset({"client-a", "client-b"})
CONTAINMENT = {"ev": "open", "client-a": "counts", "client-b": "counts", "unattributed": "titles"}

# Id prefixes each outbox owner may open, revise or revoke (text before the last "-<n>").
PREFIXES = {
    "ev-lane-1": frozenset({"el"}),
    "ev-lane-2": frozenset({"em"}),
    "hub-1": frozenset({"hx"}),
    "ca-lane-1": frozenset({"ca"}),
    "cb-lane-1": frozenset({"cb"}),
}
# Outboxes whose session relays the owner's own answers.
OWNER_RELAYS = frozenset({"hub-1"})

# The session that writes each fixture outbox.
OWNERS = {"ev.md": "ev-lane-1", "hub-relay.md": "hub-1", "hostile.md": "ev-lane-2", "edge.md": "ev-lane-1"}

FIRST_SEEN = {
    "ob:el-1": "2026-12-01T09:00Z",
    "ob:el-2": "2026-12-01T10:00Z",
    "ob:el-3": "2026-12-01T10:30Z",
    "ob:el-4": "2026-12-01T13:30Z",
    "ob:el-6": "2026-12-01T15:00Z",
    "ob:el-7": "2026-12-02T09:30Z",
    "ob:el-8": "2026-12-02T07:00Z",
    "ob:hx-1": "2026-12-01T09:20Z",
    "ob:hx-2": "2026-12-01T12:10Z",
    "ob:hx-3": "2026-12-02T08:05Z",
    "ob:hx-4": "2026-12-02T09:40Z",
    "ob:hx-5": "2026-12-02T10:05Z",
}


def raw_lines(name: str) -> list[str]:
    """Non-blank lines of a fixture outbox, without newlines (leading spaces kept)."""
    text = (FIXTURES / "outbox" / name).read_text(encoding="utf-8")
    return [ln for ln in text.split("\n") if ln.strip()]


def load_lines(name: str) -> list[tuple[str, Line]]:
    """(owner, Line) for every fixture line that parses."""
    out = []
    for ln in raw_lines(name):
        parsed = envelope.parse(ln)
        if parsed is not None:
            out.append((OWNERS[name], parsed))
    return out


def load_prs() -> list[dict]:
    return json.loads((FIXTURES / "prs.json").read_text(encoding="utf-8"))


def load_golden() -> list[dict]:
    return json.loads((FIXTURES / "golden" / "fold.json").read_text(encoding="utf-8"))


def dump(items) -> list[dict]:
    """Items as plain JSON-style dicts (tuples become lists)."""
    return json.loads(json.dumps([dataclasses.asdict(i) for i in items]))


def mkline(id: str, rev: int, kind: str, **kw) -> Line:
    """Build a Line directly, without the parser."""
    return Line(id=id, rev=rev, kind=kind, **kw)


def ask(id: str, rev: int = 1, **kw) -> Line:
    """An owner ask with sensible defaults, overridable per field."""
    fields = dict(to="owner", scope="mac", needs="owner", due="2026-12-01T10:00Z",
                  by="ev-lane-1", body="question")
    fields.update(kw)
    return mkline(id, rev, "ask", **fields)


def sample_item(**kw) -> Item:
    fields = dict(
        id="ob:el-1", client="ev", project="ev/general", kind="owner_ask", class_=None,
        title="a title", url="https://example.invalid/x", sources=("ob:el-1",),
        needs_owner=True, opened_at="2026-12-01T09:00:00Z",
        waiting_since="2026-12-01T09:00:00Z", due=None, state="open", closed_at=None,
        closed_by=None, closed_by_source=None,
    )
    fields.update(kw)
    return Item(**fields)
