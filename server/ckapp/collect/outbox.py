"""Read-only incremental outbox reader. The source tree is never a write target.

A cursor is a plain JSON-able dict {"inode": int, "offset": int}, or None for a first read.
scan finds the outboxes: an owner's file is read only from the crew dir the portfolio binds it
to. read_new walks to a file one path component at a time with no link followed, so a link
swapped in after the scan is refused (UnsafeOutbox) rather than read.
"""
from __future__ import annotations

import collections
import errno
import glob
import os
import stat

from ..fold import RESERVED_OUTBOX

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def discover(root: str, owners: dict[str, str]) -> list[tuple[str, str]]:
    """Sorted (owner, path) pairs for <root>/<owners[owner]>/outbox*/<owner>.md; see scan."""
    return scan(root, owners)[0]


def scan(root: str, owners: dict[str, str]) -> tuple[list[tuple[str, str]], int, int]:
    """Return (outboxes, duplicate_owners, unbound).

    Only <root>/<owners[o]>/outbox*/<o>.md is read, as an absolute path with no symlink in it.
    The reserved owner file is skipped. Any other .md file that is not an owner's file in its
    bound crew dir (another crew dir, or an owner with no binding) is ignored and counted in
    unbound. A stem found twice inside its bound crew dir is skipped at both paths and counted
    once in duplicate_owners.
    """
    real_root = os.path.realpath(root)
    seen = collections.defaultdict(list)
    unbound = 0
    for path in sorted(glob.glob(os.path.join(glob.escape(root), "*", "outbox*", "*.md"))):
        owner = os.path.basename(path)[: -len(".md")]
        if owner == RESERVED_OUTBOX or not _plain(path, root, real_root):
            continue
        if owners.get(owner) == os.path.basename(os.path.dirname(os.path.dirname(path))):
            seen[owner].append(path)
        else:
            unbound += 1
    found = sorted((owner, paths[0]) for owner, paths in seen.items() if len(paths) == 1)
    return found, len(seen) - len(found), unbound


def _plain(path: str, root: str, real_root: str) -> bool:
    """True when path has no symlink in it: its real path is where it sits under the real root."""
    return os.path.realpath(path) == os.path.join(real_root, os.path.relpath(path, root))


class UnsafeOutbox(Exception):
    """An outbox path with a link or a non-directory on the way, or a file that is not regular."""


def read_new(root: str, relpath: str, cursor: dict | None) -> tuple[list[str], dict, bool]:
    """Read the complete lines appended to <root>/<relpath> since cursor.

    Returns (lines, new cursor, reset). root is opened as a directory (a link there is
    followed); each directory on relpath, then the file, is opened relative to its parent with
    O_NOFOLLOW, so a link or non-directory anywhere below root raises UnsafeOutbox, as does a
    file that is not regular. Every fd is closed. reset is true when the cursor no longer fits
    the file (another inode, or it shrank); the file is then read from the start. A partial last
    line is held back until its newline arrives. Bytes that are not UTF-8 are replaced.
    """
    *dirs, name = relpath.split(os.sep)
    fds = []
    try:
        fds.append(os.open(root, os.O_RDONLY | os.O_DIRECTORY))
        for part in dirs:
            fds.append(_open_below(fds[-1], part, DIR_FLAGS))
        fds.append(_open_below(fds[-1], name, FILE_FLAGS))
        info = os.fstat(fds[-1])
        if not stat.S_ISREG(info.st_mode):
            raise UnsafeOutbox("outbox is not a regular file")
        reset = _stale(info, cursor)
        start = 0 if cursor is None or reset else cursor["offset"]
        os.lseek(fds[-1], start, os.SEEK_SET)
        data = _read_all(fds[-1])
    finally:
        for fd in fds:
            os.close(fd)
    complete = data[: data.rfind(b"\n") + 1]
    lines = complete.decode("utf-8", errors="replace").split("\n")[:-1]
    return lines, {"inode": info.st_ino, "offset": start + len(complete)}, reset


def _open_below(parent_fd: int, name: str, flags: int) -> int:
    """Open name inside the directory parent_fd without following a link."""
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as err:
        if err.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeOutbox("outbox path has a link or a non-directory in it") from None
        raise


def _read_all(fd: int) -> bytes:
    chunks = []
    while chunk := os.read(fd, 1 << 16):
        chunks.append(chunk)
    return b"".join(chunks)


def _stale(info: os.stat_result, cursor: dict | None) -> bool:
    """True when the cursor no longer fits the file: another inode, or the file shrank."""
    return cursor is not None and (info.st_ino != cursor["inode"] or info.st_size < cursor["offset"])
