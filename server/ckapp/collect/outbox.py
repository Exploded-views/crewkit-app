"""Read-only incremental outbox reader. The source tree is never a write target.

A cursor is a plain JSON-able dict {"inode": int, "offset": int}, or None for a first read.
Symlinks are never followed: a path with a symlink anywhere below the root is not an outbox.
"""
from __future__ import annotations

import collections
import errno
import glob
import os
import stat

from ..fold import RESERVED_OUTBOX


def discover(root: str) -> list[tuple[str, str]]:
    """Sorted (owner, path) pairs for <root>/*/outbox*/*.md; see scan."""
    return scan(root)[0]


def scan(root: str) -> tuple[list[tuple[str, str]], int]:
    """Return (outboxes, duplicate_owners): sorted (owner, path) pairs, and how many owners were skipped.

    owner is the file stem. Only .md files directly in a directory whose name starts with
    "outbox", directly under a child of root, are found. A file whose stem is "owner" is
    skipped, and so is any path with a symlink in it (or whose real path is outside root). An
    owner found at more than one path is skipped at every path and counted once.
    Sorted by (owner, path).
    """
    real_root = os.path.realpath(root)
    pattern = os.path.join(glob.escape(root), "*", "outbox*", "*.md")
    paths = [path for path in glob.glob(pattern) if _plain(path, root, real_root)]
    owners = [(os.path.splitext(os.path.basename(path))[0], path) for path in paths]
    owners = [pair for pair in owners if pair[0] != RESERVED_OUTBOX]
    seen = collections.Counter(owner for owner, _ in owners)
    found = sorted(pair for pair in owners if seen[pair[0]] == 1)
    return found, sum(1 for count in seen.values() if count > 1)


def _plain(path: str, root: str, real_root: str) -> bool:
    """True when path has no symlink in it: its real path is where it sits under the real root."""
    return os.path.realpath(path) == os.path.join(real_root, os.path.relpath(path, root))


class UnsafeOutbox(Exception):
    """An outbox path that is a link, or not a regular file, at the moment it is opened."""


def read_new(path: str, cursor: dict | None) -> tuple[list[str], dict, bool]:
    """Return (lines, new_cursor, reset): the complete lines after the cursor, without their newline.

    Opens the file 'rb' only and never writes, renames, truncates or touches it. Seeks to the
    cursor offset and consumes only complete lines (ending in a newline); a partial last line is
    left for the next call, so the new offset sits after the last newline read. reset is true when
    the cursor no longer fits the file (another inode, or the file shrank), judged from the one
    fstat of the open file; the read then restarts at offset 0 and the caller drops that
    outbox's cached lines. A cursor of None is not a reset. Each line is decoded as utf-8 with errors="replace"
    after the whole line is read (a character split across a partial tail is never broken).
    The new cursor carries the file's current inode and the new offset.

    The open itself refuses a final-component link (O_NOFOLLOW) and anything but a regular file
    (O_NONBLOCK keeps a FIFO from blocking), raising UnsafeOutbox, so a file swapped for a link
    after discovery is never read.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as err:
        if err.errno == errno.ELOOP:
            raise UnsafeOutbox("outbox is a link") from None
        raise
    with open(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise UnsafeOutbox("outbox is not a regular file")
        reset = _stale(info, cursor)
        start = 0 if cursor is None or reset else cursor["offset"]
        handle.seek(start)
        data = handle.read()
    complete = data[: data.rfind(b"\n") + 1]
    lines = [raw.decode("utf-8", errors="replace") for raw in complete.split(b"\n")[:-1]]
    return lines, {"inode": info.st_ino, "offset": start + len(complete)}, reset


def _stale(info: os.stat_result, cursor: dict | None) -> bool:
    """True when the cursor no longer fits the file: another inode, or the file shrank."""
    return cursor is not None and (info.st_ino != cursor["inode"] or info.st_size < cursor["offset"])
