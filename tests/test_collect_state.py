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

RELPATH = "ev/outbox/ev-lane-1.md"
CURSOR = {"inode": 7, "offset": 99}
VALID = "el-101@1 ask to=owner scope=crewkit-app#21 needs=owner due=2026-12-01T10:15Z by=ev-lane-1 | choose retry policy"
ODD = ('el-110@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:15Z by=ev-lane-1 | '
       'say "hi" café \\ back ' + chr(0x2028) + ' end')


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class StateTests(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.root = self.crew()
        self.dir = self.tmp / "hub-state"
        self.file = self.dir / "lines" / C.cache_name(self.root / RELPATH, self.root)

    def open(self, **kw):
        return state.State(str(self.dir), str(self.root), **kw)

    def test_modes_are_0700_and_0600_even_under_a_loose_umask(self):
        self.addCleanup(os.umask, os.umask(0))
        st = self.open()
        st.save_first_seen({"ob:el-101": C.NOW_S})
        st.save_outbox(RELPATH, CURSOR, [VALID])
        self.assertEqual(mode(self.dir), 0o700)
        self.assertEqual(mode(self.dir / "lines"), 0o700)
        for path in (self.dir / "first_seen.json", self.file):
            self.assertEqual(mode(path), 0o600, path)

    def test_an_existing_loose_dir_is_tightened(self):
        self.dir.mkdir(mode=0o755)
        os.chmod(self.dir, 0o755)
        self.open()
        self.assertEqual(mode(self.dir), 0o700)

    def test_first_seen_round_trips(self):
        st = self.open()
        self.assertEqual(st.first_seen(), {})
        stamps = {"ob:el-101": C.NOW_S, "gh:example-org/crewkit-app#12": "2026-12-01T21:00:00Z"}
        st.save_first_seen(stamps)
        self.assertEqual(self.open().first_seen(), stamps)
        self.assertEqual(json.loads((self.dir / "first_seen.json").read_text()), stamps)

    def test_an_outbox_round_trips_as_one_file_holding_cursor_and_lines(self):
        st = self.open()
        self.assertEqual(st.load_outbox(RELPATH), (None, []))
        st.save_outbox(RELPATH, CURSOR, [VALID, ODD])
        self.assertEqual(st.load_outbox(RELPATH), (CURSOR, [VALID, ODD]))
        self.assertEqual(self.open().load_outbox(RELPATH), (CURSOR, [VALID, ODD]))
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8")),
                         {"cursor": CURSOR, "lines": [VALID, ODD]})
        self.assertEqual(os.listdir(self.dir / "lines"), [self.file.name])

    def test_each_outbox_has_its_own_file_and_a_save_replaces_the_whole_file(self):
        st = self.open()
        other = "ev/outbox/ev-lane-2.md"
        st.save_outbox(RELPATH, CURSOR, [VALID])
        st.save_outbox(other, {"inode": 8, "offset": 1}, [ODD])
        st.save_outbox(RELPATH, {"inode": 9, "offset": 5}, [ODD])
        self.assertEqual(st.load_outbox(RELPATH), ({"inode": 9, "offset": 5}, [ODD]))
        self.assertEqual(st.load_outbox(other), ({"inode": 8, "offset": 1}, [ODD]))
        self.assertEqual(len(os.listdir(self.dir / "lines")), 2)

    def test_a_missing_or_unreadable_outbox_file_reads_as_a_restart_from_zero(self):
        st = self.open()
        good = {"cursor": CURSOR, "lines": [VALID]}
        bad = [b"", b"{not json", b"\xff\xfe", b"[]", b"null", b"{}", b'{"cursor": null, "lines": []}',
               json.dumps({"cursor": {"inode": 1}, "lines": []}).encode(),
               json.dumps({"cursor": {"inode": "1", "offset": 2}, "lines": []}).encode(),
               json.dumps({"cursor": CURSOR, "lines": "text"}).encode(),
               json.dumps({"cursor": CURSOR, "lines": [VALID, 7]}).encode()]
        st.save_outbox(RELPATH, CURSOR, [VALID])
        self.assertEqual(json.loads(self.file.read_text()), good)
        for raw in bad:
            self.file.write_bytes(raw)
            self.assertEqual(st.load_outbox(RELPATH), (None, []), raw)
        self.file.unlink()
        self.assertEqual(st.load_outbox(RELPATH), (None, []))

    def test_a_bool_negative_or_non_int_cursor_reads_as_a_restart(self):
        """P1.5 nit F4: inode and offset must be real ints (not bool) and not negative."""
        st = self.open()
        st.save_outbox(RELPATH, CURSOR, [VALID])
        bad_cursors = [{"inode": True, "offset": 5}, {"inode": 7, "offset": False},
                       {"inode": True, "offset": True}, {"inode": -1, "offset": 5},
                       {"inode": 7, "offset": -1}, {"inode": 1.5, "offset": 5},
                       {"inode": 7, "offset": 2.0}, {"inode": None, "offset": 5},
                       {"inode": 7, "offset": None}, [7, 99], "7:99", 7]
        for cursor in bad_cursors:
            self.file.write_text(json.dumps({"cursor": cursor, "lines": [VALID]}), encoding="utf-8")
            self.assertEqual(st.load_outbox(RELPATH), (None, []), cursor)

    def test_a_zero_cursor_and_big_ints_are_still_accepted(self):
        st = self.open()
        for cursor in ({"inode": 0, "offset": 0}, {"inode": 2 ** 40, "offset": 2 ** 33}):
            st.save_outbox(RELPATH, cursor, [VALID])
            self.assertEqual(st.load_outbox(RELPATH), (cursor, [VALID]))

    def test_lines_that_are_not_a_list_of_str_read_as_a_restart(self):
        st = self.open()
        st.save_outbox(RELPATH, CURSOR, [VALID])
        for lines in ("text", None, {"a": VALID}, [VALID, None], [VALID, 7], [VALID, ["x"]], [VALID, {"x": "y"}]):
            self.file.write_text(json.dumps({"cursor": CURSOR, "lines": lines}), encoding="utf-8")
            self.assertEqual(st.load_outbox(RELPATH), (None, []), lines)

    def test_an_oserror_on_read_restarts_instead_of_raising(self):
        st = self.open()
        st.save_outbox(RELPATH, CURSOR, [VALID])
        self.file.unlink()
        self.file.mkdir()  # reading a directory raises an OSError that is not FileNotFoundError
        self.assertEqual(st.load_outbox(RELPATH), (None, []))
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertEqual(st.load_outbox(RELPATH), (None, []))

    def test_an_odd_relpath_stays_inside_the_lines_dir(self):
        st = self.open()
        for odd in ("../evil", "a/b", "", ".", "..", "x\x00y", "a\\b", "/etc/passwd"):
            st.save_outbox(odd, CURSOR, [VALID])
            self.assertEqual(st.load_outbox(odd), (CURSOR, [VALID]), repr(odd))
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["crew", "hub-state"])
        self.assertEqual(os.listdir(self.dir), ["lines"])
        self.assertEqual(len(os.listdir(self.dir / "lines")), 8)

    def test_writes_are_atomic_through_os_replace(self):
        st = self.open()
        with mock.patch("os.replace", wraps=os.replace) as replace:
            st.save_outbox(RELPATH, CURSOR, [VALID])
        self.assertEqual(replace.call_count, 1)
        src, dst = (os.fspath(a) for a in replace.call_args.args)
        self.assertNotEqual(src, dst)
        self.assertEqual(os.path.basename(dst), self.file.name)
        self.assertEqual(os.path.realpath(os.path.dirname(src)), os.path.realpath(self.dir / "lines"))
        self.assertEqual(os.path.realpath(os.path.dirname(dst)), os.path.realpath(self.dir / "lines"))
        self.assertFalse(os.path.exists(src))

    def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp_file(self):
        st = self.open()
        st.save_first_seen({"ob:el-101": C.NOW_S})
        st.save_outbox(RELPATH, CURSOR, [VALID])
        listing = sorted(os.listdir(self.dir)), sorted(os.listdir(self.dir / "lines"))
        before = self.file.read_bytes()
        seen_before = (self.dir / "first_seen.json").read_bytes()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                st.save_outbox(RELPATH, {"inode": 9, "offset": 9}, [ODD])
            with self.assertRaises(OSError):
                st.save_first_seen({"ob:el-102": C.NOW_S})
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual((self.dir / "first_seen.json").read_bytes(), seen_before)
        self.assertEqual((sorted(os.listdir(self.dir)), sorted(os.listdir(self.dir / "lines"))), listing)
        self.assertEqual(st.load_outbox(RELPATH), (CURSOR, [VALID]))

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
        st.save_first_seen({"ob:el-101": C.NOW_S})
        st.save_outbox(RELPATH, CURSOR, [VALID, ODD])
        st.load_outbox(RELPATH)
        self.assertEqual(C.tree_state(self.root), before)

    def test_readonly_state_reads_empty_and_refuses_every_write(self):
        st = state.State(str(self.dir), str(self.root), readonly=True)
        self.assertFalse(self.dir.exists())
        self.assertEqual(st.first_seen(), {})
        self.assertEqual(st.load_outbox(RELPATH), (None, []))
        for call in (lambda: st.save_first_seen({}),
                     lambda: st.save_outbox(RELPATH, CURSOR, [VALID]),
                     lambda: st.write_atomic(str(self.dir / "x"), b"x")):
            with self.assertRaises(state.ReadOnly):
                call()
        self.assertFalse(self.dir.exists())

    def test_readonly_state_reads_what_a_writer_saved(self):
        self.open().save_outbox(RELPATH, CURSOR, [VALID])
        ro = state.State(str(self.dir), str(self.root), readonly=True)
        self.assertEqual(ro.load_outbox(RELPATH), (CURSOR, [VALID]))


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
