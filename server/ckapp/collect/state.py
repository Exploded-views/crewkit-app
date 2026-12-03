"""Hub-owned state: cursors, a cache of valid outbox lines, first-seen stamps.

Layout under the state dir (mode 0700): cursors.json {path: {inode, offset}}, first_seen.json
{item_id: "YYYY-MM-DDTHH:MM:SSZ"}, lines/<key>.jsonl (mode 0700 dir; the key is a name the caller picks). Files are mode 0600.
Each record in a lines file is one JSON string (the raw line), and only lines for which
envelope.parse(line) is not None are ever stored. Every write is atomic: a temp file in the same
directory, then os.replace; a failed write leaves the old file and no stray temp file.
The source tree (the outbox root) is never a write target.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile

from .. import envelope

#: Mode of the state dir and its lines dir. Files come from mkstemp, which makes them 0600.
DIR_MODE = 0o700
_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _inside(path: str, root: str) -> bool:
    """True when path is root or below it; both are already resolved."""
    return os.path.commonpath([path, root]) == root


class UnsafePath(ValueError):
    """A state or write path that is under the outbox root, outside the state dir, or an unsafe name."""


class ReadOnly(RuntimeError):
    """A write was attempted on a read-only State (used by --dry-run)."""


class State:
    """The state dir. directory and outbox_root are str paths.

    Construction creates the directory (0700, tightened if it already exists) unless readonly is
    true, in which case nothing is created and reads of missing files give empty results.
    It raises UnsafePath when the resolved (symlinks followed) state dir is the outbox root or
    inside it, or when the lines dir is a symlink (it must be its own real path). An owner name must match [A-Za-z0-9][A-Za-z0-9._-]* without "..", else UnsafePath.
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

    def cursors(self) -> dict[str, dict]:
        """{outbox path: cursor}; {} when nothing is saved."""
        return self._load("cursors.json")

    def save_cursors(self, cursors: dict[str, dict]) -> None:
        self._save("cursors.json", cursors)

    def lines(self, owner: str) -> list[str]:
        """The cached raw lines for an outbox owner, oldest first; [] when none."""
        raw = self._read(self._owner_file(owner))
        return [json.loads(record) for record in raw.splitlines() if record]

    def append_lines(self, owner: str, lines: list[str]) -> int:
        """Append the lines that envelope.parse accepts; return how many were stored."""
        path = self._owner_file(owner)
        valid = [text for text in lines if envelope.parse(text) is not None]
        if valid:
            records = "".join(json.dumps(text) + "\n" for text in valid)
            self.write_atomic(path, self._read(path) + records.encode("utf-8"))
        return len(valid)

    def drop_lines(self, owner: str) -> None:
        """Remove the owner's cache (an outbox reset)."""
        path = self._owner_file(owner)
        self._require_writable()
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)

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

    def _owner_file(self, owner: str) -> str:
        if _OWNER.fullmatch(owner) is None or ".." in owner:
            raise UnsafePath("unsafe outbox owner name")
        return os.path.join(self._lines, owner + ".jsonl")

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
