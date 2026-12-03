"""Server configuration (plan 3.2). Loaded from TOML with tomllib; stdlib only."""
from __future__ import annotations

from dataclasses import dataclass

LEVELS = ("open", "titles", "counts")
RESERVED_CLIENT = "unattributed"


@dataclass(frozen=True)
class Config:
    """bind_host, bind_port, db_path, tokens_path, clients {codename: level}, intervals {source: secs}."""

    bind_host: str
    bind_port: int
    db_path: str
    tokens_path: str
    clients: dict
    intervals: dict


def load(path: str) -> Config:
    """Parse the TOML file at path into a Config.

    Top-level keys: bind_host, port (becomes bind_port), db_path, tokens_path. Tables:
    [clients] maps codename to open|titles|counts (any other level raises ValueError) and
    [intervals] maps source name to seconds. The reserved client "unattributed" is always
    present in the result with level "open".
    """
    raise NotImplementedError


def check_bind(host: str) -> None:
    """Raise ValueError for "0.0.0.0", "::", "" and any host that is not a literal IP address.

    A literal loopback or other specific IP address is accepted.
    """
    raise NotImplementedError
