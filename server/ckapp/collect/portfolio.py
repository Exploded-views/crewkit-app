"""Portfolio config: which clients exist, how walled they are, and where everything lives.

The file is TOML (tomllib). Keys:

* [clients.<codename>]: containment (open|titles|counts, required), walled (bool, default
  false), orgs (list of GitHub orgs, on fold.DEFAULT_CLIENT only).
* [lanes]: lane name -> client codename.
* [outboxes]: root (a directory holding <crew>/outbox*/<owner>.md), owner_relays (list of
  outbox owners that relay the owner's answers), [outboxes.owners] (required): outbox owner ->
  the crew dir its outbox lives in, [outboxes.prefixes]: outbox owner -> list of id prefixes
  (the text before the last "-<n>").
* [gh]: owner_login (the owner's GitHub login), token_path (a file holding the token).
* [ingest]: url, token_path.
* [state]: dir.

load() refuses (ValueError, message never echoing config values): a walled client whose
containment is not counts, orgs on a walled client, orgs on any client but fold.DEFAULT_CLIENT
(so orgs without that client too), an owners table that is missing, holds a name that does not
fully match CODENAME, binds the owner "owner", or binds a crew dir that is not text matching
CODENAME, an ingest url that is not https (http is allowed only for
127.0.0.1, ::1 and localhost, matched exactly on the parsed host), a client codename that does not fully match
CODENAME, a lane naming an unknown client, a missing section or key, or a wrong type. Paths are
not checked for existence.
"""
from __future__ import annotations

import re
import tomllib
import urllib.parse
from dataclasses import dataclass, field

from .. import fold, model

#: A client codename must match this in full.
CODENAME = re.compile(r"[a-z0-9][a-z0-9-]*")
#: Hosts where the ingest url may be plain http.
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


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
    owners: dict[str, str] = field(default_factory=dict)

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
    doc = _read(path)
    clients = _clients(_table(doc, "clients"))
    outboxes = _table(doc, "outboxes")
    gh = _table(doc, "gh")
    ingest = _table(doc, "ingest")
    return Portfolio(
        clients=clients,
        lanes=_lanes(_table(doc, "lanes"), clients),
        outbox_root=_text(outboxes, "root"),
        prefixes=_prefixes(_table(outboxes, "prefixes")),
        owner_relays=frozenset(_texts(outboxes.get("owner_relays"))),
        gh_owner_login=_text(gh, "owner_login"),
        gh_token_path=_text(gh, "token_path"),
        ingest_url=_ingest_url(ingest),
        ingest_token_path=_text(ingest, "token_path"),
        state_dir=_text(_table(doc, "state"), "dir"),
        owners=_owners(_table(outboxes, "owners")),
    )


def _read(path: str) -> dict:
    with open(path, "rb") as handle:
        try:
            return tomllib.load(handle)
        except tomllib.TOMLDecodeError:
            raise ValueError("portfolio is not valid TOML") from None


def _table(parent: dict, key: str) -> dict:
    value = parent.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key}: missing or not a table")
    return value


def _text(parent: dict, key: str) -> str:
    value = parent.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key}: missing or not text")
    return value


def _ingest_url(table: dict) -> str:
    url = _text(table, "url")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOOPBACK):
        raise ValueError("ingest: url must be https, or http on a loopback host")
    return url


def _texts(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("expected a list of text")
    return value


def _clients(table: dict) -> dict[str, Client]:
    return {name: _client(name, entry) for name, entry in table.items()}


def _client(name: str, entry: object) -> Client:
    if CODENAME.fullmatch(name) is None:
        raise ValueError("clients: codename not allowed")
    if not isinstance(entry, dict):
        raise ValueError("clients: entry is not a table")
    containment = entry.get("containment")
    if containment not in model.CONTAINMENTS:
        raise ValueError("clients: containment missing or unknown")
    walled = entry.get("walled", False)
    if not isinstance(walled, bool):
        raise ValueError("clients: walled is not a boolean")
    orgs = tuple(_texts(entry.get("orgs", [])))
    if walled and containment != "counts":
        raise ValueError("clients: a walled client must be counts")
    if walled and orgs:
        raise ValueError("clients: a walled client may not list orgs")
    if orgs and name != fold.DEFAULT_CLIENT:
        raise ValueError("clients: only the default client may list orgs")
    return Client(name=name, containment=containment, walled=walled, orgs=orgs)


def _lanes(table: dict, clients: dict[str, Client]) -> dict[str, str]:
    for client in table.values():
        if not isinstance(client, str) or client not in clients:
            raise ValueError("lanes: unknown client")
    return dict(table)


def _owners(table: dict) -> dict[str, str]:
    for owner, crew in table.items():
        if CODENAME.fullmatch(owner) is None or owner == fold.RESERVED_OUTBOX:
            raise ValueError("owners: owner name not allowed")
        if not isinstance(crew, str) or CODENAME.fullmatch(crew) is None:
            raise ValueError("owners: crew dir name not allowed")
    return dict(table)


def _prefixes(table: dict) -> dict[str, frozenset[str]]:
    return {owner: frozenset(_texts(listed)) for owner, listed in table.items()}
