"""Portfolio config: which clients exist, how walled they are, and where everything lives.

The file is TOML (tomllib). Keys:

* [clients.<codename>]: containment (open|titles|counts, required), walled (bool, default
  false), orgs (list of GitHub orgs, open clients only).
* [lanes]: lane name -> client codename.
* [outboxes]: root (a directory holding <crew>/outbox*/<owner>.md), owner_relays (list of
  outbox owners that relay the owner's answers), [outboxes.prefixes]: outbox owner -> list of id
  prefixes (the text before the last "-<n>").
* [gh]: owner_login (the owner's GitHub login), token_path (a file holding the token).
* [ingest]: url, token_path.
* [state]: dir.

load() refuses (ValueError, message never echoing config values): a walled client whose
containment is not counts, orgs on a walled client, a client codename that does not fully match
CODENAME, a lane naming an unknown client, a missing section or key, or a wrong type. Paths are
not checked for existence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

#: A client codename must match this in full.
CODENAME = re.compile(r"[a-z0-9][a-z0-9-]*")


@dataclass(frozen=True)
class Client:
    """One configured client: codename, containment ceiling, walled flag, GitHub orgs."""

    name: str
    containment: str
    walled: bool
    orgs: tuple[str, ...]


@dataclass(frozen=True)
class Portfolio:
    """The parsed portfolio. clients excludes the reserved "unattributed" client."""

    clients: dict[str, Client]
    lanes: dict[str, str]
    outbox_root: str
    prefixes: dict[str, frozenset[str]]
    owner_relays: frozenset[str]
    gh_owner_login: str
    gh_token_path: str
    ingest_url: str
    ingest_token_path: str
    state_dir: str

    @property
    def walled(self) -> frozenset[str]:
        """Codenames of the walled clients."""
        return frozenset(name for name, client in self.clients.items() if client.walled)

    @property
    def containment(self) -> dict[str, str]:
        """{codename: containment} for the configured clients."""
        return {name: client.containment for name, client in self.clients.items()}


def load(path: str) -> Portfolio:
    """Parse the TOML file at path into a Portfolio, or raise ValueError (see module doc)."""
    raise NotImplementedError
