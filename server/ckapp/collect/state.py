"""Hub-owned state: cursors, a cache of valid outbox lines, first-seen stamps.

Layout under the state dir (mode 0700): cursors.json {path: {inode, offset}}, first_seen.json
{item_id: "YYYY-MM-DDTHH:MM:SSZ"}, lines/<owner>.jsonl (mode 0700 dir). Files are mode 0600.
Each record in a lines file is one JSON string (the raw line), and only lines for which
envelope.parse(line) is not None are ever stored. Every write is atomic: a temp file in the same
directory, then os.replace; a failed write leaves the old file and no stray temp file.
The source tree (the outbox root) is never a write target.
"""
from __future__ import annotations


class UnsafePath(ValueError):
    """A state or write path that is under the outbox root, outside the state dir, or an unsafe name."""


class ReadOnly(RuntimeError):
    """A write was attempted on a read-only State (used by --dry-run)."""


class State:
    """The state dir. directory and outbox_root are str paths.

    Construction creates the directory (0700, tightened if it already exists) unless readonly is
    true, in which case nothing is created and reads of missing files give empty results.
    It raises UnsafePath when the resolved (symlinks followed) state dir is the outbox root or
    inside it. An owner name must match [A-Za-z0-9][A-Za-z0-9._-]* without "..", else UnsafePath.
    """

    def __init__(self, directory: str, outbox_root: str, *, readonly: bool = False):
        raise NotImplementedError

    def cursors(self) -> dict[str, dict]:
        """{outbox path: cursor}; {} when nothing is saved."""
        raise NotImplementedError

    def save_cursors(self, cursors: dict[str, dict]) -> None:
        raise NotImplementedError

    def lines(self, owner: str) -> list[str]:
        """The cached raw lines for an outbox owner, oldest first; [] when none."""
        raise NotImplementedError

    def append_lines(self, owner: str, lines: list[str]) -> int:
        """Append the lines that envelope.parse accepts; return how many were stored."""
        raise NotImplementedError

    def drop_lines(self, owner: str) -> None:
        """Remove the owner's cache (an outbox reset)."""
        raise NotImplementedError

    def first_seen(self) -> dict[str, str]:
        raise NotImplementedError

    def save_first_seen(self, stamps: dict[str, str]) -> None:
        raise NotImplementedError

    def write_atomic(self, path: str, data: bytes) -> None:
        """Write data to path (mode 0600) via a temp file and os.replace.

        Raises UnsafePath, before touching the disk, when the resolved path is under the outbox
        root or not inside the state dir. Raises ReadOnly on a read-only State.
        """
        raise NotImplementedError
