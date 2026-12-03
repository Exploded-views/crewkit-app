"""Constant problem+json bodies and limits. Bodies are never built from request input."""
from __future__ import annotations

import json

CONTENT_TYPE = "application/problem+json"
MAX_BODY = 256 * 1024


def _problem(status: int, title: str) -> bytes:
    doc = {"type": "about:blank", "title": title, "status": status}
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


BAD_REQUEST = _problem(400, "Bad Request")
UNAUTHORIZED = _problem(401, "Unauthorized")
NOT_FOUND = _problem(404, "Not Found")
CONFLICT = _problem(409, "Conflict")
LENGTH_REQUIRED = _problem(411, "Length Required")
TOO_LARGE = _problem(413, "Payload Too Large")
UNPROCESSABLE = _problem(422, "Unprocessable Content")
INTERNAL = _problem(500, "Internal Server Error")
