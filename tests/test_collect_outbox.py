import builtins
import contextlib
import io
import json
import os
import signal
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


def found(root, owners=None):
    """The (owner, path) pairs scan finds, with the owners map defaulting to the fixture's."""
    return outbox.scan(str(root), C.OWNERS if owners is None else owners)[0]


class ScanTests(C.CollectCase):
    def test_fixture_order_owner_from_stem_and_owner_file_skipped(self):
        root = self.crew()
        self.assertTrue((root / "ev" / "outbox" / "owner.md").exists())
        expected = [
            ("ca-lane-1", str(root / "ca" / "outbox" / "ca-lane-1.md")),
            ("ev-lane-1", str(root / "ev" / "outbox" / "ev-lane-1.md")),
            ("ev-lane-2", str(root / "ev" / "outbox" / "ev-lane-2.md")),
            ("hub-1", str(root / "hub" / "outbox" / "hub-1.md")),
        ]
        self.assertEqual(outbox.scan(str(root), C.OWNERS), (expected, 0, 0))
        self.assertEqual(outbox.discover(str(root), C.OWNERS), expected)

    def test_only_outbox_star_dirs_directly_under_the_bound_crew_dir_and_md_files(self):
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
        owners = {"w-lane-1": "a", "w-lane-2": "a", "w-lane-3": "a", "w-lane-4": "a",
                  "w-lane-5": "a", "w-lane-6": "b"}
        got = found(root, owners)
        self.assertEqual(got, [
            ("w-lane-1", str(root / "a" / "outbox" / "w-lane-1.md")),
            ("w-lane-2", str(root / "a" / "outbox2" / "w-lane-2.md")),
            ("w-lane-6", str(root / "b" / "outbox" / "w-lane-6.md")),
        ])
        self.assertTrue(all(isinstance(o, str) and isinstance(p, str) for o, p in got))

    def test_a_stem_found_twice_inside_the_bound_crew_dir_is_skipped_at_both_paths(self):
        root = self.crew()
        ev = root / "ev" / "outbox" / "ev-lane-1.md"
        touch(root / "ev" / "outbox-old" / "ev-lane-1.md", ev.read_bytes())
        got, dup, unbound = outbox.scan(str(root), C.OWNERS)
        self.assertEqual([owner for owner, _ in got], ["ca-lane-1", "ev-lane-2", "hub-1"])
        self.assertEqual((dup, unbound), (1, 0))
        self.assertFalse(any(path.endswith("ev-lane-1.md") for _, path in got))

    def test_a_same_stem_file_under_another_crew_dir_is_ignored_and_counted(self):
        root = self.crew()
        want = found(root)
        touch(root / "ca" / "outbox" / "ev-lane-2.md", b"")          # another crew dir, same stem
        touch(root / "hub" / "outbox-old" / "ev-lane-1.md", b"")     # even in an outbox*-named dir
        got, dup, unbound = outbox.scan(str(root), C.OWNERS)
        self.assertEqual(got, want)                                  # the bound outboxes still read
        self.assertEqual((dup, unbound), (0, 2))

    def test_an_unbound_copy_can_neither_silence_nor_impersonate_the_bound_outbox(self):
        root = self.crew()
        want = str(root / "hub" / "outbox" / "hub-1.md")
        touch(root / "ev" / "outbox" / "hub-1.md", b"")              # the stem hub-1 under ev
        got, dup, unbound = outbox.scan(str(root), C.OWNERS)
        self.assertIn(("hub-1", want), got)                          # not silenced: no duplicate
        self.assertEqual([p for o, p in got if o == "hub-1"], [want])  # not impersonated
        self.assertEqual((dup, unbound), (0, 1))
        os.unlink(want)                                              # the bound file gone
        got, dup, unbound = outbox.scan(str(root), C.OWNERS)
        self.assertNotIn("hub-1", [o for o, _ in got])               # the copy is not read instead
        self.assertEqual((dup, unbound), (0, 1))

    def test_an_owner_with_no_binding_reads_nothing(self):
        root = self.crew()
        owners = {k: v for k, v in C.OWNERS.items() if k != "ev-lane-2"}
        got = found(root, owners)
        self.assertEqual([owner for owner, _ in got], ["ca-lane-1", "ev-lane-1", "hub-1"])
        self.assertEqual(found(root, {}), [])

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
        owners = dict(C.OWNERS, **{"link-lane-1": "ev", "link-lane-2": "ev", "sym-lane-1": "ev",
                                   "out-lane-1": "ev", "out-lane-2": "linked-crew"})
        got = found(root, owners)
        self.assertEqual([owner for owner, _ in got], ["ca-lane-1", "ev-lane-1", "ev-lane-2", "hub-1"])
        self.assertEqual([path for _, path in got if path.endswith("ev-lane-1.md")], [str(src)])

    def test_empty_root(self):
        root = self.tmp / "empty"
        root.mkdir()
        self.assertEqual(outbox.scan(str(root), C.OWNERS), ([], 0, 0))


class Reader(C.CollectCase):
    """A case with rn(path, cursor): read_new for a path under root (default: the temp dir)."""

    def rn(self, path, cursor, root=None):
        root = self.tmp if root is None else root
        return outbox.read_new(str(root), os.path.relpath(path, root), cursor)


class ReadNewTests(Reader):
    def setUp(self):
        super().setUp()
        self.path = touch(self.tmp / "d" / "outbox" / "w-lane-1.md",
                          (LINE + "\n").encode() + b"free text line\n")

    def test_fresh_read_returns_every_complete_line(self):
        root = self.crew()
        src = root / "ev" / "outbox" / "ev-lane-1.md"
        lines, cur, _ = self.rn(src, None, root)
        self.assertEqual(lines, src.read_text(encoding="utf-8").split("\n")[:-1])
        self.assertEqual(len(lines), 5)
        self.assertEqual(cur, cursor_of(src))
        json.dumps(cur)
        self.assertEqual(self.rn(src, None, root)[2], False)

    def test_resume_returns_only_appended_lines(self):
        _, cur, _ = self.rn(self.path, None)
        append(self.path, b"second\nthird\n")
        lines, cur2, _ = self.rn(self.path, cur)
        self.assertEqual(lines, ["second", "third"])
        self.assertEqual(cur2, cursor_of(self.path))
        self.assertEqual(self.rn(self.path, cur2), ([], cur2, False))

    def test_partial_last_line_is_held_until_completed(self):
        _, cur, _ = self.rn(self.path, None)
        append(self.path, b"first\npart")
        lines, cur2, _ = self.rn(self.path, cur)
        self.assertEqual(lines, ["first"])
        self.assertEqual(cur2["offset"], cur["offset"] + len(b"first\n"))
        again, cur3, _ = self.rn(self.path, cur2)
        self.assertEqual((again, cur3), ([], cur2))
        append(self.path, b"ial done\n")
        lines, cur4, _ = self.rn(self.path, cur3)
        self.assertEqual(lines, ["partial done"])
        self.assertEqual(cur4, cursor_of(self.path))

    def test_a_file_that_never_ends_in_a_newline_yields_nothing_for_the_tail(self):
        path = touch(self.tmp / "n" / "outbox" / "x.md", b"only partial")
        self.assertEqual(self.rn(path, None),
                         ([], {"inode": os.stat(path).st_ino, "offset": 0}, False))

    def test_truncation_restarts_at_zero(self):
        _, cur, _ = self.rn(self.path, None)
        self.path.write_bytes(b"new one\n")  # same inode, shorter
        lines, cur2, reset = self.rn(self.path, cur)
        self.assertTrue(reset)
        self.assertEqual(lines, ["new one"])
        self.assertEqual(cur2, cursor_of(self.path))

    def test_inode_change_restarts_at_zero_even_when_not_smaller(self):
        data = self.path.read_bytes()
        _, cur, _ = self.rn(self.path, None)
        swap = self.path.with_name("swap.tmp")
        swap.write_bytes(data.replace(b"one more", b"ONE MORE"))
        os.replace(swap, self.path)
        self.assertNotEqual(os.stat(self.path).st_ino, cur["inode"])
        self.assertGreaterEqual(os.stat(self.path).st_size, cur["offset"])
        lines, cur2, reset = self.rn(self.path, cur)
        self.assertTrue(reset)
        self.assertEqual(lines, [LINE.replace("one more", "ONE MORE"), "free text line"])
        self.assertEqual(cur2, cursor_of(self.path))

    def test_reset_flag_is_false_for_a_first_read_and_for_growth(self):
        _, cur, first = self.rn(self.path, None)
        self.assertIs(first, False)
        append(self.path, b"more\n")
        _, _, grown = self.rn(self.path, cur)
        self.assertIs(grown, False)

    def test_is_reset_is_gone_and_the_flag_comes_from_the_one_fstat(self):
        self.assertFalse(hasattr(outbox, "is_reset"))
        _, cur, _ = self.rn(self.path, None)
        self.path.write_bytes(b"x\n")
        with mock.patch("os.stat", side_effect=AssertionError("a second stat")):
            lines, _, reset = self.rn(self.path, cur)
        self.assertEqual((lines, reset), (["x"], True))

    def test_bytes_that_are_not_utf8_are_replaced(self):
        path = touch(self.tmp / "u" / "outbox" / "x.md", b"bad \xff byte\ncaf\xc3\xa9\n")
        lines, _, _ = self.rn(path, None)
        self.assertEqual(lines, ["bad � byte", "café"])

    def test_a_character_split_across_the_partial_tail_is_not_broken(self):
        path = touch(self.tmp / "m" / "outbox" / "x.md", b"caf\xc3\xa9 one\n")
        _, cur, _ = self.rn(path, None)
        append(path, b"caf\xc3")
        self.assertEqual(self.rn(path, cur), ([], cur, False))
        append(path, b"\xa9 two\n")
        lines, _, _ = self.rn(path, cur)
        self.assertEqual(lines, ["café two"])

    def test_a_root_that_is_itself_a_link_is_followed(self):
        real = self.tmp / "real-root"
        touch(real / "c" / "outbox" / "x.md", b"one\n")
        os.symlink(real, self.tmp / "root-link")
        lines, cur, _ = outbox.read_new(str(self.tmp / "root-link"), "c/outbox/x.md", None)
        self.assertEqual(lines, ["one"])
        self.assertEqual(cur, cursor_of(real / "c" / "outbox" / "x.md"))


class OpenSafetyTests(Reader):
    """read_new walks root/crew/outbox/file without following a link, and reads only regular files."""

    def setUp(self):
        super().setUp()
        self.real = touch(self.tmp / "real" / "outbox" / "x.md", (LINE + "\n").encode("utf-8"))

    def unsafe(self, relpath):
        with self.assertRaises(outbox.UnsafeOutbox, msg=relpath):
            outbox.read_new(str(self.tmp), relpath, None)

    def test_the_plain_path_reads(self):
        self.assertEqual(self.rn(self.real, None)[0], [LINE])

    def test_a_file_symlink_is_refused_at_open(self):
        os.symlink(self.real, self.real.parent / "link.md")
        self.unsafe("real/outbox/link.md")

    def test_an_outbox_dir_symlink_is_refused(self):
        os.symlink(self.real.parent, self.tmp / "real" / "outbox-link")
        self.unsafe("real/outbox-link/x.md")

    def test_a_crew_dir_symlink_is_refused(self):
        os.symlink(self.tmp / "real", self.tmp / "crew-link")
        self.unsafe("crew-link/outbox/x.md")

    def test_a_crew_dir_swapped_for_a_symlink_after_a_good_read_is_refused(self):
        _, cur, _ = self.rn(self.real, None)
        moved = self.tmp / "real-moved"
        os.rename(self.tmp / "real", moved)
        os.symlink(moved, self.tmp / "real")
        with self.assertRaises(outbox.UnsafeOutbox):
            outbox.read_new(str(self.tmp), "real/outbox/x.md", cur)

    def test_an_outbox_dir_swapped_for_a_symlink_after_a_good_read_is_refused(self):
        _, cur, _ = self.rn(self.real, None)
        moved = self.tmp / "real" / "outbox-moved"
        os.rename(self.real.parent, moved)
        os.symlink(moved, self.tmp / "real" / "outbox")
        with self.assertRaises(outbox.UnsafeOutbox):
            outbox.read_new(str(self.tmp), "real/outbox/x.md", cur)

    def test_a_non_directory_on_the_way_is_refused(self):
        touch(self.tmp / "plain-file", b"x")
        self.unsafe("plain-file/outbox/x.md")
        touch(self.tmp / "real" / "not-a-dir", b"x")
        self.unsafe("real/not-a-dir/x.md")

    def test_a_root_that_is_not_a_directory_is_an_oserror_not_an_outbox_refusal(self):
        touch(self.tmp / "plain-root", b"x")
        with self.assertRaises(NotADirectoryError):
            outbox.read_new(str(self.tmp / "plain-root"), "real/outbox/x.md", None)

    def test_a_fifo_as_a_directory_component_is_refused_without_blocking(self):
        os.mkfifo(self.tmp / "real" / "pipe-dir")

        def stuck(signum, frame):
            raise AssertionError("read_new blocked on a FIFO directory component")

        previous = signal.signal(signal.SIGALRM, stuck)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        self.addCleanup(signal.alarm, 0)
        signal.alarm(5)
        self.unsafe("real/pipe-dir/x.md")

    def test_a_directory_in_place_of_the_file_is_refused(self):
        (self.real.parent / "dir.md").mkdir()
        self.unsafe("real/outbox/dir.md")

    def test_a_fifo_is_refused_without_blocking(self):
        fifo = self.real.parent / "pipe.md"
        os.mkfifo(fifo)

        def stuck(signum, frame):
            raise AssertionError("read_new blocked on a FIFO")

        previous = signal.signal(signal.SIGALRM, stuck)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        self.addCleanup(signal.alarm, 0)  # runs first: the alarm is off before the handler goes back
        signal.alarm(5)
        self.unsafe("real/outbox/pipe.md")

    def test_every_fd_is_closed_on_success_and_on_every_refusal(self):
        os.symlink(self.real, self.real.parent / "link.md")
        os.symlink(self.real.parent, self.tmp / "real" / "outbox-link")
        os.symlink(self.tmp / "real", self.tmp / "crew-link")
        touch(self.tmp / "plain-file", b"x")
        os.mkfifo(self.real.parent / "pipe.md")
        (self.real.parent / "dir.md").mkdir()
        cases = ["real/outbox/x.md", "real/outbox/link.md", "real/outbox-link/x.md",
                 "crew-link/outbox/x.md", "plain-file/outbox/x.md", "real/outbox/pipe.md",
                 "real/outbox/dir.md", "real/outbox/missing.md", "nowhere/outbox/x.md"]

        def stuck(signum, frame):
            raise AssertionError("read_new blocked")

        previous = signal.signal(signal.SIGALRM, stuck)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        self.addCleanup(signal.alarm, 0)
        signal.alarm(5)
        for relpath in cases:
            for _ in range(2):
                before = C.fd_count()
                try:
                    outbox.read_new(str(self.tmp), relpath, None)
                except outbox.UnsafeOutbox:
                    self.assertNotEqual(relpath, cases[0], relpath)
                except OSError:
                    self.assertIn(relpath, ("real/outbox/missing.md", "nowhere/outbox/x.md"))
                else:
                    self.assertEqual(relpath, cases[0])
                self.assertEqual(C.fd_count(), before, relpath)


class SourceUntouchedTests(C.CollectCase):
    def test_bytes_and_mtimes_unchanged_after_reads(self):
        root = self.crew()
        before = C.tree_state(root)
        for owner, path in found(root):
            rel = os.path.relpath(path, root)
            _, cur, _ = outbox.read_new(str(root), rel, None)
            outbox.read_new(str(root), rel, cur)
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
            raw.append((str(file), flags, kwargs.get("dir_fd")))
            return real_os_open(file, flags, *args, **kwargs)

        reads = found(root)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(builtins, "open", spy))
            stack.enter_context(mock.patch.object(io, "open", spy))
            stack.enter_context(mock.patch.object(os, "open", os_spy))
            for name in MUTATORS:
                if hasattr(os, name):
                    stack.enter_context(mock.patch.object(os, name, deny))
            for owner, path in reads:
                rel = os.path.relpath(path, root)
                _, cur, _ = outbox.read_new(str(root), rel, None)
                outbox.read_new(str(root), rel, cur)
        touched = [mode for name, mode in seen if name.startswith(str(root))]
        self.assertTrue(all(mode == "rb" for mode in touched), touched)
        writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        mine = [(n, f, d) for n, f, d in raw if d is not None or n.startswith(str(root))]
        self.assertTrue(all(f & writes == 0 for _, f, _ in mine), mine)
        # the root itself is opened as a directory; every step below it is relative and link-free
        walked = [(n, f) for n, f, d in mine if d is not None]
        self.assertTrue(all(f & os.O_NOFOLLOW for _, f in walked), walked)
        self.assertGreaterEqual(len(walked), 3 * 2 * len(reads))  # crew dir, outbox dir, file; twice

    def test_read_only_source_is_readable(self):
        root = self.crew()
        src = root / "ev" / "outbox" / "ev-lane-1.md"
        want = src.read_bytes()
        os.chmod(src, 0o444)
        os.chmod(src.parent, 0o555)
        self.addCleanup(os.chmod, src.parent, 0o755)
        got = found(root)
        self.assertIn(("ev-lane-1", str(src)), got)
        lines, cur, _ = outbox.read_new(str(root), "ev/outbox/ev-lane-1.md", None)
        self.assertEqual("\n".join(lines) + "\n", want.decode())
        self.assertEqual(src.read_bytes(), want)


if __name__ == "__main__":
    unittest.main()
