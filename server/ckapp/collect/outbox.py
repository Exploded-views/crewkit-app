"""Read-only incremental outbox reader. The source tree is never a write target.

A cursor is a plain JSON-able dict {"inode": int, "offset": int}, or None for a first read.
"""
from __future__ import annotations


def discover(root: str) -> list[tuple[str, str]]:
    """Sorted (owner, path) pairs for <root>/*/outbox*/*.md; both are str.

    owner is the file stem. A file whose stem is "owner" is skipped. Only .md files directly in
    a directory whose name starts with "outbox", directly under a child of root, are found.
    Sorted by (owner, path).
    """
    raise NotImplementedError


def is_reset(path: str, cursor: dict | None) -> bool:
    """True when the file's inode differs from the cursor's or its size is below the cursor's offset.

    The caller drops that outbox's cached lines when this is true. A cursor of None is not a
    reset (there is nothing cached to drop).
    """
    raise NotImplementedError


def read_new(path: str, cursor: dict | None) -> tuple[list[str], dict]:
    """Return (lines, new_cursor): the complete lines after the cursor, without their newline.

    Opens the file 'rb' only and never writes, renames, truncates or touches it. Seeks to the
    cursor offset and consumes only complete lines (ending in a newline); a partial last line is
    left for the next call, so the new offset sits after the last newline read. When is_reset()
    is true the read restarts at offset 0. Each line is decoded as utf-8 with errors="replace"
    after the whole line is read (a character split across a partial tail is never broken).
    The new cursor carries the file's current inode and the new offset.
    """
    raise NotImplementedError
