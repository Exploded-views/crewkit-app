"""Hub-owned state: one file per outbox (cursor and cache of valid lines), first-seen stamps.

Layout under the state dir (mode 0700): first_seen.json {item_id: "YYYY-MM-DDTHH:MM:SSZ"} and
lines/<sha256(outbox path relative to the root)>.json (mode 0700 dir) holding
{"cursor": {inode, offset}, "lines": [raw line, ...]}. The cursor and the lines of an outbox
move together in one write, and a missing or unreadable file means "read that outbox from the
start". Files are mode 0600. Every write is atomic: a temp file in the same directory, then
os.replace; a failed write leaves the old file and no stray temp file.
The source tree (the outbox root) is never a write target.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile

#: Mode of the state dir and its lines dir. Files come from mkstemp, which makes them 0600.
DIR_MODE = 0o700


def _inside(path: str, root: str) -> bool:
    """True when path is root or below it; both are already resolved."""
    return os.path.commonpath([path, root]) == root


def _count(value) -> bool:
    """True for a real int (never a bool) that is not negative."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class UnsafePath(ValueError):
    """A state or write path that is under the outbox root, outside the state dir, or a symlinked lines dir."""


class ReadOnly(RuntimeError):
    """A write was attempted on a read-only State (used by --dry-run)."""


class State:
    """The state dir. directory and outbox_root are str paths.

    Construction creates the directory (0700, tightened if it already exists) unless readonly is
    true, in which case nothing is created and reads of missing files give empty results.
    It raises UnsafePath when the resolved (symlinks followed) state dir is the outbox root or
    inside it, or when the lines dir is a symlink (it must be its own real path).
    """

    def __init__(self, directory: str, outbox_root: str, *, readonly: bool = False):
        self._root = os.path.realpath(outbox_root)
        self._dir = os.path.realpath(directory)
        self._lines = os.path.join(self._dir, "lines")
        self._readonly = readonly
        if _inside(self._dir, self._root):
            raise UnsafePath("the state dir is inside the outbox root")
        if not readonly:
            self._make_private(self._dir)
        if os.path.realpath(self._lines) != self._lines:
            raise UnsafePath("the lines dir is a symlink")
        if not readonly:
            self._make_private(self._lines)

    @staticmethod
    def _make_private(path: str) -> None:
        os.makedirs(path, mode=DIR_MODE, exist_ok=True)
        os.chmod(path, DIR_MODE)

    def load_outbox(self, relpath: str) -> tuple[dict | None, list[str]]:
        """The saved (cursor, valid raw lines) of the outbox at relpath; (None, []) when the file
        is missing, unreadable (an OSError included) or malformed (a cursor inode or offset that
        is not a non-negative int, lines that are not a list of str), which makes the caller read
        that outbox again from offset 0."""
        try:
            saved = json.loads(self._read(self._outbox_file(relpath)))
            cursor, lines = saved["cursor"], saved["lines"]
            if (isinstance(cursor, dict) and _count(cursor["inode"]) and _count(cursor["offset"])
                    and isinstance(lines, list) and all(isinstance(text, str) for text in lines)):
                return cursor, lines
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None, []

    def save_outbox(self, relpath: str, cursor: dict, lines: list[str]) -> None:
        """Save the cursor and the lines of one outbox together, in one atomic write."""
        data = json.dumps({"cursor": cursor, "lines": lines}, sort_keys=True)
        self.write_atomic(self._outbox_file(relpath), data.encode("utf-8"))

    def first_seen(self) -> dict[str, str]:
        return self._load("first_seen.json")

    def save_first_seen(self, stamps: dict[str, str]) -> None:
        self._save("first_seen.json", stamps)

    def write_atomic(self, path: str, data: bytes) -> None:
        """Write data to path (mode 0600) via a temp file and os.replace.

        Raises UnsafePath, before touching the disk, when the resolved path is under the outbox
        root or not inside the state dir. Raises ReadOnly on a read-only State.
        """
        self._require_writable()
        target = os.path.realpath(path)
        if _inside(target, self._root):
            raise UnsafePath("refusing to write under the outbox root")
        if target == self._dir or not _inside(target, self._dir):
            raise UnsafePath("refusing to write outside the state dir")
        handle, temp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".tmp-")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            os.replace(temp, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp)
            raise

    def _require_writable(self) -> None:
        if self._readonly:
            raise ReadOnly("the state is read-only")

    def _outbox_file(self, relpath: str) -> str:
        """lines/<sha256 of the outbox path relative to the root>.json: no two outboxes share one."""
        return os.path.join(self._lines, hashlib.sha256(relpath.encode("utf-8")).hexdigest() + ".json")

    def _read(self, path: str) -> bytes:
        try:
            with open(path, "rb") as handle:
                return handle.read()
        except FileNotFoundError:
            return b""

    def _load(self, name: str) -> dict:
        raw = self._read(os.path.join(self._dir, name))
        return json.loads(raw) if raw else {}

    def _save(self, name: str, value: dict) -> None:
        self.write_atomic(os.path.join(self._dir, name), json.dumps(value, sort_keys=True).encode("utf-8"))
