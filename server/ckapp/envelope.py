"""Outbox line parser for the crew envelope (PROTOCOL 5.1 and 5.1a shapes).

Three shapes are read, always from the start of the line:

* full:      <id>@<rev> <kind> key=value ... [| body]
* short:     <id>@<rev> <kind> [key=value ...] [| body]   (no to=, for ack/intent/done/blocked/nack)
* inverted:  <kind> <id>@<rev> [key=value ...] [| body]   (ack, done, intent, revoke)

Parsing is strict: a repeated header key, an unknown key, a malformed value or a missing required
field makes the whole line invalid (None); nothing is read partly. Only header fields and the body
are returned. The body is the raw text after the first " | ".
It may hold anything; it is data and never a source of header fields. Sanitising happens later.

TODO: swap to the crew envelope v2 reader when it ships; keep parse() as the only entry point.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

#: The id token (id and rev together) must match this pattern in full.
ID_PATTERN = r"^[a-z][a-z0-9-]*-\d+@\d+$"
_ID_RE = re.compile(ID_PATTERN, re.ASCII)
_SEPARATOR = " | "
_CHECK = " check="
MAX_BYTES = 2000

KINDS = (
    "task", "ask", "answer", "ruling", "info", "ack", "intent", "done",
    "blocked", "nack", "revoke", "status", "followup",
)
SHORT_KINDS = ("ack", "intent", "done", "blocked", "nack")
INVERTED_KINDS = KINDS

_TO = r"(?:[a-z][a-z0-9-]{0,39}|all:[A-Za-z0-9._#@:-]{1,80})"
_SCOPE = r"[A-Za-z0-9._#@:-]{1,80}"
_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z"
_REF = r"[a-z][a-z0-9-]*-[0-9]+@[0-9]+"


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.ASCII)


_TO_RE = _rx(_TO)
_SCOPE_RE = _rx(_SCOPE)
_TIME_RE = _rx(_TIME)
_REF_RE = _rx(_REF)
_NEEDS_RE = _rx(r"(?:owner|none)")
_CLASS_RE = _rx(r"[DG]")
_STEP_RE = _rx(r"[0-9]{1,3}")
_DEP_RE = _rx(_REF + r"(?:," + _REF + r"){0,19}")
_BY_RE = _rx(r"(?:" + _TO + r"|owner|owner-script)")
_MODEL_RE = _rx(r"opus")

# Allowed header keys per shape, each with the full-match pattern its value must satisfy.
_FULL_KEYS = {
    "to": _TO_RE, "scope": _SCOPE_RE, "needs": _NEEDS_RE, "class": _CLASS_RE, "due": _TIME_RE,
    "eta": _TIME_RE, "decide_by": _TIME_RE, "default": _SCOPE_RE, "re": _REF_RE, "dep": _DEP_RE,
    "sup": _REF_RE, "model": _MODEL_RE, "by": _BY_RE, "via": _TO_RE,
}
_SHORT_KEYS = {"to": _TO_RE, "step": _STEP_RE, "by": _BY_RE}
_INVERTED_KEYS = {"to": _TO_RE, "re": _REF_RE, "by": _BY_RE}
_FULL_REQUIRED = ("to", "scope", "needs", "due", "by")


@dataclass(frozen=True)
class Line:
    """One parsed outbox line.

    id is the bare id without the revision (for example "ev-31"); rev is the integer revision.
    Absent header fields are None. short is True for a short line (only to, step and by). inverted is True for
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


def _fields(tokens: list[str], allowed: dict) -> dict[str, str] | None:
    """{key: value} from key=value tokens, or None on a repeat, an unknown key or a bad value."""
    out: dict[str, str] = {}
    for token in tokens:
        key, eq, value = token.partition("=")
        if not eq or key in out or key not in allowed:
            return None
        if allowed[key].fullmatch(value) is None:
            return None
        out[key] = value
    return out


def _ref(token: str) -> tuple[str, int] | None:
    if _ID_RE.fullmatch(token) is None:
        return None
    ident, _, rev = token.partition("@")
    return ident, int(rev)


def parse(text: str) -> Line | None:
    """Parse one outbox line, or return None when it fits no strict shape.

    Free text, shapes found mid-line, a leading space, an unknown kind or key, a repeated key, a
    malformed value, a missing required field, an id token that does not match ID_PATTERN, or a line
    over MAX_BYTES all give None. A trailing newline is ignored. Header fields come only from the
    text before the first " | "; the body is returned unchanged. A "check=" text on a short line is
    dropped, as the canonical reader does; it is never a header on a full or inverted line.
    """
    if not isinstance(text, str):
        return None
    text = text.rstrip("\r\n")
    if "\n" in text or "\r" in text or len(text) > MAX_BYTES:
        return None
    try:
        if len(text.encode("utf-8")) > MAX_BYTES:
            return None
    except UnicodeEncodeError:
        return None
    bar = text.find(_SEPARATOR)
    cut = text.find(_CHECK)
    has_check = cut >= 0 and (bar < 0 or cut < bar)
    if has_check:
        header, body = text[:cut], None
    elif bar >= 0:
        header, body = text[:bar], text[bar + len(_SEPARATOR):]
    else:
        header, body = text, None
    tokens = header.split(" ")
    if len(tokens) < 3:
        return None
    if tokens[0] in INVERTED_KINDS:
        return _inverted(tokens, has_check, body)
    ref = _ref(tokens[0])
    kind = tokens[1]
    if ref is None or kind not in KINDS:
        return None
    rest = tokens[2:]
    if any(t.startswith(("scope=", "needs=", "due=")) for t in rest):
        return None if has_check else _full(ref, kind, rest, body)
    return _short(ref, kind, rest, body)


def _full(ref, kind, rest, body):
    found = _fields(rest, _FULL_KEYS)
    if found is None or any(key not in found for key in _FULL_REQUIRED):
        return None
    return Line(
        id=ref[0], rev=ref[1], kind=kind, to=found["to"], scope=found["scope"], needs=found["needs"],
        due=found["due"], by=found["by"], via=found.get("via"), re=found.get("re"), body=body,
    )


def _short(ref, kind, rest, body):
    if kind not in SHORT_KINDS:
        return None
    found = _fields(rest, _SHORT_KEYS)
    if found is None or "by" not in found or ("step" in found and kind != "intent"):
        return None
    return Line(id=ref[0], rev=ref[1], kind=kind, to=found.get("to"), by=found["by"], short=True, body=body)


def _inverted(tokens, has_check, body):
    ref = _ref(tokens[1])
    if ref is None or has_check:
        return None
    found = _fields(tokens[2:], _INVERTED_KEYS)
    if found is None or "by" not in found:
        return None
    return Line(
        id=ref[0], rev=ref[1], kind=tokens[0], to=found.get("to"), by=found["by"], re=found.get("re"),
        inverted=True, body=body,
    )
