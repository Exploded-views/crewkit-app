"""Outbox line parser for the crew envelope (PROTOCOL 5.1 and 5.1a shapes).

Three shapes are read, always from the start of the line:

* full:      <id>@<rev> <kind> key=value ... [| body]
* short:     <id>@<rev> <kind> [key=value ...] [| body]   (no to=, for ack/intent/done/blocked/nack)
* inverted:  <kind> <id>@<rev> [key=value ...] [| body]   (ack, done, intent, revoke)

Only header fields and the body are returned. The body is the raw text after the first " | ".
It may hold anything; it is data and never a source of header fields. Sanitising happens later.
"""
from __future__ import annotations

from dataclasses import dataclass

#: The id token (id and rev together) must match this pattern in full.
ID_PATTERN = r"^[a-z][a-z0-9-]*-\d+@\d+$"

KINDS = (
    "task", "ask", "answer", "ruling", "info", "ack", "intent", "done",
    "blocked", "nack", "revoke", "status", "followup",
)
SHORT_KINDS = ("ack", "intent", "done", "blocked", "nack")
INVERTED_KINDS = ("ack", "done", "intent", "revoke")


@dataclass(frozen=True)
class Line:
    """One parsed outbox line.

    id is the bare id without the revision (for example "ev-31"); rev is the integer revision.
    Absent header fields are None. short is True for a short line (no to=). inverted is True for
    the "<kind> <id>@<rev>" form. body is the raw text after the first " | ", or None.
    """

    id: str
    rev: int
    kind: str
    to: str | None = None
    scope: str | None = None
    needs: str | None = None
    due: str | None = None
    by: str | None = None
    via: str | None = None
    re: str | None = None
    short: bool = False
    inverted: bool = False
    body: str | None = None


def parse(text: str) -> Line | None:
    """Parse one outbox line, or return None when it fits no shape.

    Free text, shapes found mid-line, a leading space, an unknown kind, or an id token that
    does not match ID_PATTERN all give None. A trailing newline is ignored. Header fields come
    only from the text before the first " | "; the body is returned unchanged.
    """
    raise NotImplementedError
