#!/usr/bin/env python3
"""Render the systemd --user unit and the Traefik file-provider config (P1.5 stub; not implemented).

API the tests expect:
  load(path) -> dict          read a deploy toml and validate it (ValueError on any refusal)
  validate(doc) -> dict       check every value, return the normalised settings (ValueError)
  render(doc) -> dict         {"crewkit-status-api.service": text, "traefik/crewkit-status.yml": text};
                              validates first, so nothing is produced for a refused doc
  main(argv) -> int           --config FILE --out DIR; 0 on success, 2 with a one-line error on refusal
"""
from __future__ import annotations

SERVICE_NAME = "crewkit-status-api.service"
TRAEFIK_NAME = "traefik/crewkit-status.yml"


def load(path: str) -> dict:
    raise NotImplementedError


def validate(doc: dict) -> dict:
    raise NotImplementedError


def render(doc: dict) -> dict:
    raise NotImplementedError


def main(argv: list[str] | None = None) -> int:
    raise NotImplementedError


if __name__ == "__main__":
    raise SystemExit(main())
