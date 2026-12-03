import json
import os
import stat
import unittest
from unittest import mock

try:
    from . import helpers as H
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_collect as C

from ckapp.collect import state

VALID = "el-101@1 ask to=owner scope=crewkit-app#21 needs=owner due=2026-12-01T10:15Z by=ev-lane-1 | choose retry policy"
ODD = ('el-110@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:15Z by=ev-lane-1 | '
       'say "hi" café \\ back ' + chr(0x2028) + ' end')
FREE = "remember to check the dashboard before the call"


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class StateTests(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.root = self.crew()
        self.dir = self.tmp / "hub-state"

    def open(self, **kw):
        return state.State(str(self.dir), str(self.root), **kw)

    def test_modes_are_0700_and_0600_even_under_a_loose_umask(self):
        self.addCleanup(os.umask, os.umask(0))
        st = self.open()
        st.save_cursors({"p": {"inode": 1, "offset": 2}})
        st.save_first_seen({"ob:el-101": C.NOW_S})
        st.append_lines("ev-lane-1", [VALID])
        self.assertEqual(mode(self.dir), 0o700)
        self.assertEqual(mode(self.dir / "lines"), 0o700)
        for path in (self.dir / "cursors.json", self.dir / "first_seen.json",
                     self.dir / "lines" / "ev-lane-1.jsonl"):
            self.assertEqual(mode(path), 0o600, path)

    def test_an_existing_loose_dir_is_tightened(self):
        self.dir.mkdir(mode=0o755)
        os.chmod(self.dir, 0o755)
        self.open()
        self.assertEqual(mode(self.dir), 0o700)

    def test_cursors_and_first_seen_round_trip(self):
        st = self.open()
        self.assertEqual(st.cursors(), {})
        self.assertEqual(st.first_seen(), {})
        cursors = {"/x/outbox/a.md": {"inode": 7, "offset": 99}}
        stamps = {"ob:el-101": C.NOW_S, "gh:example-org/crewkit-app#12": "2026-12-01T21:00:00Z"}
        st.save_cursors(cursors)
        st.save_first_seen(stamps)
        again = self.open()
        self.assertEqual(again.cursors(), cursors)
        self.assertEqual(again.first_seen(), stamps)
        self.assertEqual(json.loads((self.dir / "cursors.json").read_text()), cursors)
        self.assertEqual(json.loads((self.dir / "first_seen.json").read_text()), stamps)

    def test_lines_keep_only_valid_envelope_lines_as_json_strings(self):
        st = self.open()
        self.assertEqual(st.lines("ev-lane-1"), [])
        self.assertEqual(st.append_lines("ev-lane-1", [VALID, FREE, ODD]), 2)
        self.assertEqual(st.append_lines("ev-lane-1", [FREE]), 0)
        self.assertEqual(st.append_lines("ev-lane-1", [VALID]), 1)
        self.assertEqual(st.lines("ev-lane-1"), [VALID, ODD, VALID])
        self.assertEqual(self.open().lines("ev-lane-1"), [VALID, ODD, VALID])
        raw = (self.dir / "lines" / "ev-lane-1.jsonl").read_bytes().split(b"\n")
        self.assertEqual(raw[-1], b"")
        self.assertEqual([json.loads(r) for r in raw[:-1]], [VALID, ODD, VALID])
        self.assertEqual(st.lines("ev-lane-2"), [])

    def test_drop_lines_removes_only_that_owners_cache(self):
        st = self.open()
        st.append_lines("ev-lane-1", [VALID])
        st.append_lines("ev-lane-2", [VALID])
        st.drop_lines("ev-lane-1")
        self.assertEqual(st.lines("ev-lane-1"), [])
        self.assertEqual(st.lines("ev-lane-2"), [VALID])
        st.drop_lines("never-seen")

    def test_unsafe_owner_names_refused(self):
        st = self.open()
        for bad in ("../evil", "a/b", "", ".", "..", ".hidden", "x\x00y", "a\\b"):
            with self.assertRaises(state.UnsafePath, msg=repr(bad)):
                st.append_lines(bad, [VALID])
            with self.assertRaises(state.UnsafePath, msg=repr(bad)):
                st.lines(bad)
            with self.assertRaises(state.UnsafePath, msg=repr(bad)):
                st.drop_lines(bad)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["crew", "hub-state"])

    def test_writes_are_atomic_through_os_replace(self):
        st = self.open()
        with mock.patch("os.replace", wraps=os.replace) as replace:
            st.save_cursors({"p": {"inode": 1, "offset": 2}})
        self.assertEqual(replace.call_count, 1)
        src, dst = (os.fspath(a) for a in replace.call_args.args)
        self.assertNotEqual(src, dst)
        self.assertEqual(os.path.basename(dst), "cursors.json")
        self.assertEqual(os.path.realpath(os.path.dirname(src)), os.path.realpath(self.dir))
        self.assertEqual(os.path.realpath(os.path.dirname(dst)), os.path.realpath(self.dir))
        self.assertFalse(os.path.exists(src))

    def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp_file(self):
        st = self.open()
        st.save_cursors({"p": {"inode": 1, "offset": 2}})
        st.append_lines("ev-lane-1", [VALID])
        listing = sorted(os.listdir(self.dir)), sorted(os.listdir(self.dir / "lines"))
        before = (self.dir / "cursors.json").read_bytes()
        lines_before = (self.dir / "lines" / "ev-lane-1.jsonl").read_bytes()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                st.save_cursors({"p": {"inode": 9, "offset": 9}})
            with self.assertRaises(OSError):
                st.append_lines("ev-lane-1", [ODD])
            with self.assertRaises(OSError):
                st.save_first_seen({"ob:el-101": C.NOW_S})
        self.assertEqual((self.dir / "cursors.json").read_bytes(), before)
        self.assertEqual((self.dir / "lines" / "ev-lane-1.jsonl").read_bytes(), lines_before)
        self.assertEqual((sorted(os.listdir(self.dir)), sorted(os.listdir(self.dir / "lines"))), listing)
        self.assertEqual(st.lines("ev-lane-1"), [VALID])

    def test_state_dir_inside_the_outbox_root_refused(self):
        for inside in (self.root, self.root / "ev" / "state", self.root / "ev" / "outbox" / "s"):
            with self.assertRaises(state.UnsafePath, msg=str(inside)):
                state.State(str(inside), str(self.root))
        self.assertFalse((self.root / "ev" / "state").exists())
        self.assertFalse((self.root / "ev" / "outbox" / "s").exists())

    def test_state_dir_reached_through_a_symlink_into_the_root_refused(self):
        link = self.tmp / "link"
        os.symlink(self.root / "ev", link)
        with self.assertRaises(state.UnsafePath):
            state.State(str(link / "s"), str(self.root))
        self.assertFalse((self.root / "ev" / "s").exists())

    def test_write_atomic_refuses_paths_under_the_root_or_outside_the_state_dir(self):
        st = self.open()
        existing = self.root / "ev" / "outbox" / "ev-lane-1.md"
        want = existing.read_bytes()
        before = C.tree_state(self.root)
        bad = [
            existing,
            self.root / "ev" / "outbox" / "new.md",
            self.dir / "lines" / ".." / ".." / "crew" / "ev" / "outbox" / "y.md",
            self.tmp / "elsewhere" / "x",
            self.dir.parent / "hub-state-sibling",
        ]
        for path in bad:
            with self.assertRaises(state.UnsafePath, msg=str(path)):
                st.write_atomic(str(path), b"x")
        self.assertEqual(existing.read_bytes(), want)
        self.assertEqual(C.tree_state(self.root), before)
        self.assertFalse((self.tmp / "elsewhere").exists())

    def test_write_atomic_inside_the_state_dir_works(self):
        st = self.open()
        st.write_atomic(str(self.dir / "extra.json"), b"{}")
        self.assertEqual((self.dir / "extra.json").read_bytes(), b"{}")
        self.assertEqual(mode(self.dir / "extra.json"), 0o600)

    def test_the_source_tree_is_untouched_by_every_operation(self):
        before = C.tree_state(self.root)
        st = self.open()
        st.save_cursors({"p": {"inode": 1, "offset": 2}})
        st.save_first_seen({"ob:el-101": C.NOW_S})
        st.append_lines("ev-lane-1", [VALID, ODD])
        st.drop_lines("ev-lane-1")
        self.assertEqual(C.tree_state(self.root), before)

    def test_readonly_state_reads_empty_and_refuses_every_write(self):
        st = state.State(str(self.dir), str(self.root), readonly=True)
        self.assertFalse(self.dir.exists())
        self.assertEqual(st.cursors(), {})
        self.assertEqual(st.first_seen(), {})
        self.assertEqual(st.lines("ev-lane-1"), [])
        for call in (lambda: st.save_cursors({}), lambda: st.save_first_seen({}),
                     lambda: st.append_lines("ev-lane-1", [VALID]),
                     lambda: st.drop_lines("ev-lane-1"),
                     lambda: st.write_atomic(str(self.dir / "x"), b"x")):
            with self.assertRaises(state.ReadOnly):
                call()
        self.assertFalse(self.dir.exists())

    def test_readonly_state_reads_what_a_writer_saved(self):
        self.open().append_lines("ev-lane-1", [VALID])
        ro = state.State(str(self.dir), str(self.root), readonly=True)
        self.assertEqual(ro.lines("ev-lane-1"), [VALID])


class LinesDirTests(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.root = self.crew()
        self.dir = self.tmp / "hub-state"
        self.dir.mkdir(mode=0o700)
        self.elsewhere = self.tmp / "elsewhere"
        self.elsewhere.mkdir(mode=0o755)

    def test_a_lines_dir_that_is_a_symlink_outside_the_state_dir_is_refused_and_not_chmodded(self):
        os.symlink(self.elsewhere, self.dir / "lines")
        with self.assertRaises(state.UnsafePath):
            state.State(str(self.dir), str(self.root))
        self.assertEqual(mode(self.elsewhere), 0o755)

    def test_a_lines_dir_that_is_a_symlink_inside_the_state_dir_is_refused(self):
        (self.dir / "real-lines").mkdir()
        os.symlink(self.dir / "real-lines", self.dir / "lines")
        with self.assertRaises(state.UnsafePath):
            state.State(str(self.dir), str(self.root))


if __name__ == "__main__":
    unittest.main()
