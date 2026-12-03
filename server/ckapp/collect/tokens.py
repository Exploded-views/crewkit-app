"""Token files: read once, stripped, and never echoed in an error."""
from __future__ import annotations


class TokenError(Exception):
    """A token file could not be used. The message is constant text: no path, no content."""


def read_token(path: str) -> str:
    """The token file's contents, stripped. Raises TokenError when unreadable or empty."""
    try:
        with open(path, encoding="utf-8") as handle:
            token = handle.read().strip()
    except (OSError, UnicodeDecodeError):
        raise TokenError("token file unreadable") from None
    if not token:
        raise TokenError("token file empty")
    return token
