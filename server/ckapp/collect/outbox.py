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


def discover(root: str, owners: dict[str, str]) -> list[tuple[str, str]]:
    """Sorted (owner, path) pairs for <root>/<owners[owner]>/outbox*/<owner>.md; see scan."""
    return scan(root, owners)[0]


def scan(root: str, owners: dict[str, str]) -> tuple[list[tuple[str, str]], int, int]:
    """Return (outboxes, duplicate_owners, unbound).

    P1.3b: only <root>/<owners[o]>/outbox*/<o>.md is read; a stem under a crew dir it is not
    bound to is ignored and counted in unbound; a stem found twice inside the bound crew dir is
    skipped at both paths and counted once in duplicate_owners. Not implemented yet.
    """
    raise NotImplementedError("P1.3b: scan(root, owners)")


def _plain(path: str, root: str, real_root: str) -> bool:
    """True when path has no symlink in it: its real path is where it sits under the real root."""
    return os.path.realpath(path) == os.path.join(real_root, os.path.relpath(path, root))


class UnsafeOutbox(Exception):
    """An outbox path that is a link, or not a regular file, at the moment it is opened."""


def read_new(root: str, relpath: str, cursor: dict | None) -> tuple[list[str], dict, bool]:
    """Like the P1.3 read_new, but walks relpath from root one component at a time without links.

    P1.3b: root is opened O_RDONLY|O_DIRECTORY, each directory component with O_NOFOLLOW and
    dir_fd, the file with O_RDONLY|O_NOFOLLOW|O_NONBLOCK; any link or non-directory raises
    UnsafeOutbox; every fd is closed. Not implemented yet.
    """
    raise NotImplementedError("P1.3b: read_new(root, relpath, cursor)")


def _stale(info: os.stat_result, cursor: dict | None) -> bool:
    """True when the cursor no longer fits the file: another inode, or the file shrank."""
    return cursor is not None and (info.st_ino != cursor["inode"] or info.st_size < cursor["offset"])
