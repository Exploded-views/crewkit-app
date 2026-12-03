import builtins
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import helpers as H
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_collect as C

from ckapp.collect import outbox

MUTATORS = ("rename", "replace", "remove", "unlink", "truncate", "ftruncate", "utime", "chmod",
            "chown", "rmdir", "mkdir", "makedirs", "symlink", "link")
LINE = "el-120@1 ask to=owner scope=mac needs=owner due=2026-12-02T13:00Z by=ev-lane-1 | one more"


def touch(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def append(path, data: bytes) -> None:
    with open(path, "ab") as handle:
        handle.write(data)


def cursor_of(path) -> dict:
    st = os.stat(path)
    return {"inode": st.st_ino, "offset": st.st_size}


class DiscoverTests(C.CollectCase):
    def test_fixture_order_owner_from_stem_and_owner_file_skipped(self):
        root = self.crew()
        self.assertTrue((root / "ev" / "outbox" / "owner.md").exists())
        expected = [
            ("ca-lane-1", str(root / "ca" / "outbox" / "ca-lane-1.md")),
            ("ev-lane-1", str(root / "ev" / "outbox" / "ev-lane-1.md")),
            ("ev-lane-2", str(root / "ev" / "outbox" / "ev-lane-2.md")),
            ("hub-1", str(root / "hub" / "outbox" / "hub-1.md")),
        ]
        self.assertEqual(outbox.discover(str(root)), expected)

    def test_only_outbox_star_dirs_directly_under_a_crew_dir_and_md_files(self):
        root = self.tmp / "tree"
        touch(root / "a" / "outbox" / "w-lane-1.md")
        touch(root / "a" / "outbox2" / "w-lane-2.md")
        touch(root / "a" / "outbox" / "notes.txt")
        touch(root / "a" / "outbox" / "deeper" / "w-lane-3.md")
        touch(root / "a" / "other" / "w-lane-4.md")
        touch(root / "top.md")
        touch(root / "outbox" / "w-lane-5.md")
        touch(root / "a" / "outbox" / "owner.md")
        touch(root / "b" / "outbox" / "w-lane-6.md")
        got = outbox.discover(str(root))
        self.assertEqual(got, [
            ("w-lane-1", str(root / "a" / "outbox" / "w-lane-1.md")),
            ("w-lane-2", str(root / "a" / "outbox2" / "w-lane-2.md")),
            ("w-lane-6", str(root / "b" / "outbox" / "w-lane-6.md")),
        ])
        self.assertTrue(all(isinstance(o, str) and isinstance(p, str) for o, p in got))

    def test_a_stem_found_at_more_than_one_path_is_skipped_at_every_path(self):
        root = self.crew()
        ev = root / "ev" / "outbox" / "ev-lane-1.md"
        touch(root / "ev" / "outbox-old" / "ev-lane-1.md", ev.read_bytes())
        touch(root / "ca" / "outbox" / "ev-lane-2.md", b"")
        got = outbox.discover(str(root))
        self.assertEqual([owner for owner, _ in got], ["ca-lane-1", "hub-1"])
        self.assertFalse(any(path.endswith(("ev-lane-1.md", "ev-lane-2.md")) for _, path in got))

    def test_symlinked_files_and_directories_are_ignored(self):
        root = self.crew()
        outside = self.tmp / "outside"
        touch(outside / "out-lane-1.md", (LINE + "\n").encode())
        touch(outside / "outbox" / "out-lane-2.md", (LINE + "\n").encode())
        touch(root / "ev" / "real-dir" / "sym-lane-1.md", (LINE + "\n").encode())
        src = root / "ev" / "outbox" / "ev-lane-1.md"
        os.symlink(src, root / "ev" / "outbox" / "link-lane-1.md")        # symlinked file, inside
        os.symlink(outside / "out-lane-1.md", root / "ev" / "outbox" / "link-lane-2.md")  # outside
        os.symlink(root / "ev" / "real-dir", root / "ev" / "outbox-sym")  # symlinked dir, inside
        os.symlink(outside, root / "ev" / "outbox-out")                   # symlinked dir, outside
        os.symlink(outside, root / "linked-crew")                         # symlinked crew dir
        got = outbox.discover(str(root))
        self.assertEqual([owner for owner, _ in got], ["ca-lane-1", "ev-lane-1", "ev-lane-2", "hub-1"])
        self.assertEqual([path for _, path in got if path.endswith("ev-lane-1.md")], [str(src)])

    def test_empty_root(self):
        root = self.tmp / "empty"
        root.mkdir()
        self.assertEqual(outbox.discover(str(root)), [])


class ReadNewTests(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.path = touch(self.tmp / "d" / "outbox" / "w-lane-1.md",
                          (LINE + "\n").encode() + b"free text line\n")

    def test_fresh_read_returns_every_complete_line(self):
        root = self.crew()
        src = root / "ev" / "outbox" / "ev-lane-1.md"
        lines, cur, _ = outbox.read_new(str(src), None)
        self.assertEqual(lines, src.read_text(encoding="utf-8").split("\n")[:-1])
        self.assertEqual(len(lines), 5)
        self.assertEqual(cur, cursor_of(src))
        json.dumps(cur)
        self.assertEqual(outbox.read_new(str(src), None)[2], False)

    def test_resume_returns_only_appended_lines(self):
        _, cur, _ = outbox.read_new(str(self.path), None)
        append(self.path, b"second\nthird\n")
        lines, cur2, _ = outbox.read_new(str(self.path), cur)
        self.assertEqual(lines, ["second", "third"])
        self.assertEqual(cur2, cursor_of(self.path))
        self.assertEqual(outbox.read_new(str(self.path), cur2), ([], cur2, False))

    def test_partial_last_line_is_held_until_completed(self):
        _, cur, _ = outbox.read_new(str(self.path), None)
        append(self.path, b"first\npart")
        lines, cur2, _ = outbox.read_new(str(self.path), cur)
        self.assertEqual(lines, ["first"])
        self.assertEqual(cur2["offset"], cur["offset"] + len(b"first\n"))
        again, cur3, _ = outbox.read_new(str(self.path), cur2)
        self.assertEqual((again, cur3), ([], cur2))
        append(self.path, b"ial done\n")
        lines, cur4, _ = outbox.read_new(str(self.path), cur3)
        self.assertEqual(lines, ["partial done"])
        self.assertEqual(cur4, cursor_of(self.path))

    def test_a_file_that_never_ends_in_a_newline_yields_nothing_for_the_tail(self):
        path = touch(self.tmp / "n" / "outbox" / "x.md", b"only partial")
        self.assertEqual(outbox.read_new(str(path), None),
                         ([], {"inode": os.stat(path).st_ino, "offset": 0}, False))

    def test_truncation_restarts_at_zero(self):
        _, cur, _ = outbox.read_new(str(self.path), None)
        self.path.write_bytes(b"new one\n")  # same inode, shorter
        lines, cur2, reset = outbox.read_new(str(self.path), cur)
        self.assertTrue(reset)
        self.assertEqual(lines, ["new one"])
        self.assertEqual(cur2, cursor_of(self.path))

    def test_inode_change_restarts_at_zero_even_when_not_smaller(self):
        data = self.path.read_bytes()
        _, cur, _ = outbox.read_new(str(self.path), None)
        swap = self.path.with_name("swap.tmp")
        swap.write_bytes(data.replace(b"one more", b"ONE MORE"))
        os.replace(swap, self.path)
        self.assertNotEqual(os.stat(self.path).st_ino, cur["inode"])
        self.assertGreaterEqual(os.stat(self.path).st_size, cur["offset"])
        lines, cur2, reset = outbox.read_new(str(self.path), cur)
        self.assertTrue(reset)
        self.assertEqual(lines, [LINE.replace("one more", "ONE MORE"), "free text line"])
        self.assertEqual(cur2, cursor_of(self.path))

    def test_reset_flag_is_false_for_a_first_read_and_for_growth(self):
        _, cur, first = outbox.read_new(str(self.path), None)
        self.assertIs(first, False)
        append(self.path, b"more\n")
        _, _, grown = outbox.read_new(str(self.path), cur)
        self.assertIs(grown, False)

    def test_is_reset_is_gone_and_the_flag_comes_from_the_one_fstat(self):
        self.assertFalse(hasattr(outbox, "is_reset"))
        _, cur, _ = outbox.read_new(str(self.path), None)
        self.path.write_bytes(b"x\n")
        with mock.patch("os.stat", side_effect=AssertionError("a second stat")):
            lines, _, reset = outbox.read_new(str(self.path), cur)
        self.assertEqual((lines, reset), (["x"], True))

    def test_bytes_that_are_not_utf8_are_replaced(self):
        path = touch(self.tmp / "u" / "outbox" / "x.md", b"bad \xff byte\ncaf\xc3\xa9\n")
        lines, _, _ = outbox.read_new(str(path), None)
        self.assertEqual(lines, ["bad � byte", "café"])

    def test_a_character_split_across_the_partial_tail_is_not_broken(self):
        path = touch(self.tmp / "m" / "outbox" / "x.md", b"caf\xc3\xa9 one\n")
        _, cur, _ = outbox.read_new(str(path), None)
        append(path, b"caf\xc3")
        self.assertEqual(outbox.read_new(str(path), cur), ([], cur, False))
        append(path, b"\xa9 two\n")
        lines, _, _ = outbox.read_new(str(path), cur)
        self.assertEqual(lines, ["café two"])


class OpenSafetyTests(C.CollectCase):
    """read_new opens the final path component without following a link, and only regular files."""

    def test_a_symlink_is_refused_at_open(self):
        real = touch(self.tmp / "real.md", (LINE + "\n").encode("utf-8"))
        link = self.tmp / "link.md"
        os.symlink(real, link)
        with self.assertRaises(outbox.UnsafeOutbox):
            outbox.read_new(str(link), None)

    def test_a_fifo_is_refused_without_blocking(self):
        fifo = self.tmp / "pipe.md"
        os.mkfifo(fifo)
        with self.assertRaises(outbox.UnsafeOutbox):
            outbox.read_new(str(fifo), None)


class SourceUntouchedTests(C.CollectCase):
    def test_bytes_and_mtimes_unchanged_after_reads(self):
        root = self.crew()
        before = C.tree_state(root)
        for owner, path in outbox.discover(str(root)):
            _, cur, _ = outbox.read_new(path, None)
            outbox.read_new(path, cur)
        self.assertEqual(C.tree_state(root), before)

    def test_opened_rb_only_and_nothing_mutated(self):
        root = self.crew()
        real_open = builtins.open
        seen = []

        def spy(file, mode="r", *args, **kwargs):
            seen.append((str(file), mode))
            return real_open(file, mode, *args, **kwargs)

        def deny(*args, **kwargs):
            raise AssertionError("the collector changed the source tree")

        real_os_open = os.open
        raw = []

        def os_spy(file, flags, *args, **kwargs):
            raw.append((str(file), flags))
            return real_os_open(file, flags, *args, **kwargs)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(builtins, "open", spy))
            stack.enter_context(mock.patch.object(io, "open", spy))
            stack.enter_context(mock.patch.object(os, "open", os_spy))
            for name in MUTATORS:
                if hasattr(os, name):
                    stack.enter_context(mock.patch.object(os, name, deny))
            for owner, path in outbox.discover(str(root)):
                _, cur, _ = outbox.read_new(path, None)
                outbox.read_new(path, cur)
        touched = [mode for name, mode in seen if name.startswith(str(root))]
        self.assertTrue(all(mode == "rb" for mode in touched), touched)
        writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        flags = [f for name, f in raw if name.startswith(str(root))]
        self.assertTrue(all(f & writes == 0 and f & os.O_NOFOLLOW for f in flags), flags)
        self.assertGreaterEqual(len(touched) + len(flags), 2 * len(outbox.discover(str(root))))

    def test_read_only_source_is_readable(self):
        root = self.crew()
        src = root / "ev" / "outbox" / "ev-lane-1.md"
        want = src.read_bytes()
        os.chmod(src, 0o444)
        os.chmod(src.parent, 0o555)
        self.addCleanup(os.chmod, src.parent, 0o755)
        got = outbox.discover(str(root))
        self.assertIn(("ev-lane-1", str(src)), got)
        lines, cur, _ = outbox.read_new(str(src), None)
        self.assertEqual("\n".join(lines) + "\n", want.decode())
        self.assertEqual(src.read_bytes(), want)


if __name__ == "__main__":
    unittest.main()
