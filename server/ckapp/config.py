"""Server configuration (plan 3.2). Loaded from TOML with tomllib; stdlib only."""
from __future__ import annotations

import ipaddress
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

LEVELS = ("open", "titles", "counts")
RESERVED_CLIENT = "unattributed"
CODENAME = re.compile(r"[a-z0-9][a-z0-9-]*")
DEFAULT_WEB_DIR = str(Path(__file__).resolve().parents[2] / "web")
DEFAULT_SESSION_DAYS = 30
MAX_SESSION_DAYS = 365


@dataclass(frozen=True)
class Config:
    """bind_host, bind_port, db_path, tokens_path, clients {codename: level}, intervals {source: secs}.

    P1.4 keys (all optional in the file): web_dir (str, default <repo>/web), enrol_path (str or
    None, the owner-placed enrolment file), tls (bool, Secure cookie), session_days (int, 1 to 365).
    """

    bind_host: str
    bind_port: int
    db_path: str
    tokens_path: str
    clients: dict
    intervals: dict
    web_dir: str = DEFAULT_WEB_DIR
    enrol_path: str | None = None
    tls: bool = False
    session_days: int = DEFAULT_SESSION_DAYS


def _field(doc: dict, key: str, kind: type):
    """Return doc[key] when it is present and of the given kind (a bool is never an int)."""
    value = doc.get(key)
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ValueError(f"config: {key} is missing or has the wrong type")
    return value


def _optional(doc: dict, key: str, kind: type, default):
    """doc[key] when present and of the given kind (bool only for kind bool); else the default."""
    if key not in doc:
        return default
    if kind is bool:
        if not isinstance(doc[key], bool):
            raise ValueError(f"config: {key} has the wrong type")
        return doc[key]
    return _field(doc, key, kind)


def _session_days(doc: dict) -> int:
    days = _optional(doc, "session_days", int, DEFAULT_SESSION_DAYS)
    if not 1 <= days <= MAX_SESSION_DAYS:
        raise ValueError("config: session_days must be 1 to 365")
    return days


def _clients(doc: dict) -> dict:
    clients = dict(_field(doc, "clients", dict))
    if not all(CODENAME.fullmatch(name) for name in clients):
        raise ValueError("config: a client codename must match [a-z0-9][a-z0-9-]*")
    if any(level not in LEVELS for level in clients.values()):
        raise ValueError("config: unknown containment level")
    clients.setdefault(RESERVED_CLIENT, "open")
    return clients


def _intervals(doc: dict) -> dict:
    intervals = dict(_field(doc, "intervals", dict))
    for secs in intervals.values():
        if not isinstance(secs, int) or isinstance(secs, bool) or secs <= 0:
            raise ValueError("config: an interval must be a positive number of seconds")
    return intervals


def load(path: str) -> Config:
    """Parse the TOML file at path into a Config.

    Top-level keys: bind_host, port (becomes bind_port), db_path, tokens_path. Tables:
    [clients] maps codename to open|titles|counts (any other level raises ValueError) and
    [intervals] maps source name to seconds. The reserved client "unattributed" is always
    present in the result; it is "open" unless the file sets it lower. The optional keys web_dir,
    enrol_path, tls and session_days are read when present and checked for type (and a positive
    session_days).
    """
    with open(path, "rb") as handle:
        doc = tomllib.load(handle)
    return Config(
        bind_host=_field(doc, "bind_host", str),
        bind_port=_field(doc, "port", int),
        db_path=_field(doc, "db_path", str),
        tokens_path=_field(doc, "tokens_path", str),
        clients=_clients(doc),
        intervals=_intervals(doc),
        web_dir=_optional(doc, "web_dir", str, DEFAULT_WEB_DIR),
        enrol_path=_optional(doc, "enrol_path", str, None),
        tls=_optional(doc, "tls", bool, False),
        session_days=_session_days(doc),
    )


def check_bind(host: str) -> None:
    """Raise ValueError for "0.0.0.0", "::", "" and any host that is not a literal IP address.

    A literal loopback or other specific IP address is accepted.
    """
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("bind host must be a literal IP address") from None
    # Python 3.12 reports ::ffff:0.0.0.0 as specified; unwrap a mapped address first.
    mapped = getattr(addr, "ipv4_mapped", None)
    if (mapped or addr).is_unspecified:
        raise ValueError("bind host must not be a wildcard address")
