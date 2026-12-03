"""P1.5 section D: deploy/install.sh, run with bash from Python in temp dirs.

Small tarballs are built with tarfile, including malicious ones (absolute path, .., symlink,
hardlink, device, fifo). A PATH shim records any systemctl, sudo or python3 call. No root, no
network, no systemd. Red until deploy/install.sh is written (the stub exits 99).
"""
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "deploy" / "install.sh"
HOME_PATH = re.compile(r"/(Users|home)/")
REAL_PYTHON = shutil.which("python3")
GOOD = {"server/ckapp/__init__.py": b"# one\n", "web/app.js": b"// one\n", "deploy/install.sh": b"#!/bin/sh\n"}
OTHER = {"server/ckapp/__init__.py": b"# two\n", "web/app.js": b"// two\n", "deploy/install.sh": b"#!/bin/sh\n"}


class Release(NamedTuple):
    tarball: Path
    sums: Path
    sha: str


def add_file(tar, name, data=b"x\n", mode=0o644):
    info = tarfile.TarInfo(name)
    info.size, info.mode = len(data), mode
    tar.addfile(info, io.BytesIO(data))


def add_dir(tar, name):
    info = tarfile.TarInfo(name)
    info.type, info.mode = tarfile.DIRTYPE, 0o755
    tar.addfile(info)


def add_special(tar, name, kind, linkname=""):
    info = tarfile.TarInfo(name)
    info.type, info.linkname, info.mode = kind, linkname, 0o644
    if kind in (tarfile.CHRTYPE, tarfile.BLKTYPE):
        info.devmajor, info.devminor = 1, 3
    tar.addfile(info)


def make_release(directory, files=GOOD, extra=None, name="crewkit-app-0.0.1.tar.gz", sums_lines=None) -> Release:
    """A tar.gz of files (plus whatever extra(tar) adds) and a SHA256SUMS that matches it."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    with tarfile.open(path, "w:gz") as tar:
        dirs = sorted({p for n in files for p in map(str, Path(n).parents) if p not in (".", "")})
        for d in dirs:
            add_dir(tar, d)
        for member, data in files.items():
            add_file(tar, member, data, 0o755 if member.endswith("install.sh") else 0o644)
        if extra is not None:
            extra(tar)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    sums = directory / "SHA256SUMS"
    lines = [f"{sha}  {name}"] if sums_lines is None else sums_lines
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Release(path, sums, sha)


class InstallCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "root"
        self.home = self.tmp / "home-dir"
        self.home.mkdir()
        self.log = self.tmp / "shim.log"
        shim = self.tmp / "shim"
        shim.mkdir()
        for tool in ("systemctl", "sudo", "loginctl", "systemd-run"):
            self.shim(shim / tool, f'echo "{tool} $*" >> "{self.log}"\nexit 0\n')
        # python3 passes through to the real one but records its arguments and stdin.
        self.shim(shim / "python3", f'echo "python3 $*" >> "{self.log}"\n'
                  f'if [ -t 0 ]; then exec "{REAL_PYTHON}" "$@"; fi\n'
                  f'cat > "{self.tmp}/stdin.txt"\ncat "{self.tmp}/stdin.txt" >> "{self.log}"\n'
                  f'exec "{REAL_PYTHON}" "$@" < "{self.tmp}/stdin.txt"\n')
        self.env = {"PATH": f"{shim}:{os.environ.get('PATH', '')}", "HOME": str(self.home), "LC_ALL": "C"}

    @staticmethod
    def shim(path, body):
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def run_sh(self, *args):
        return subprocess.run(["bash", str(INSTALL), *args], capture_output=True, text=True, timeout=60,
                              cwd=self.tmp, env=self.env)

    def install(self, rel, apply=False, pin=None, sums=None, root=None, extra=()):
        args = ["--tarball", str(rel.tarball), "--sums", str(sums or rel.sums), "--pin", rel.sha if pin is None else pin,
                "--root", str(root or self.root), *extra]
        if apply:
            args.append("--apply")
        return self.run_sh(*args)

    def rollback(self, apply=False):
        return self.run_sh("--rollback", "--root", str(self.root), *(["--apply"] if apply else []))

    def current(self):
        link = self.root / "current"
        return os.path.realpath(link) if link.is_symlink() else None

    def release_dir(self, sha):
        return self.root / "releases" / sha

    def previous(self):
        path = self.root / "previous"
        if path.is_symlink():
            return Path(os.readlink(path)).name
        return Path(path.read_text(encoding="utf-8").strip()).name if path.exists() else None

    def shim_log(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def assertRefused(self, res, label=""):
        self.assertNotIn(res.returncode, (0, 99), (label, res.stdout, res.stderr))
        self.assertTrue(res.stderr.strip(), label)

    def assertNothingInstalled(self, rel, label=""):
        self.assertFalse(self.release_dir(rel.sha).exists(), label)
        self.assertIsNone(self.current(), label)
        self.assertFalse((self.root / "current").exists() or (self.root / "current").is_symlink(), label)


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class DryRunTests(InstallCase):
    def test_dry_run_is_the_default_prints_the_steps_and_changes_nothing(self):
        rel = make_release(self.tmp / "r")
        res = self.install(rel)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("dry run", res.stdout.lower())
        self.assertIn(rel.sha, res.stdout)
        self.assertIn("releases", res.stdout)
        self.assertFalse(self.root.exists())
        self.assertEqual(os.listdir(self.home), [])
        self.assertNotIn("systemctl", self.shim_log())

    def test_a_dry_run_rollback_changes_nothing(self):
        first = make_release(self.tmp / "r1")
        second = make_release(self.tmp / "r2", OTHER)
        self.assertEqual(self.install(first, apply=True).returncode, 0)
        self.assertEqual(self.install(second, apply=True).returncode, 0)
        res = self.rollback()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(second.sha)))

    def test_a_dry_run_still_refuses_a_pin_mismatch(self):
        res = self.install(make_release(self.tmp / "r"), pin="a" * 64)
        self.assertRefused(res)
        self.assertFalse(self.root.exists())


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class ApplyTests(InstallCase):
    def test_apply_extracts_into_releases_sha_and_flips_current(self):
        rel = make_release(self.tmp / "r")
        res = self.install(rel, apply=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        target = self.release_dir(rel.sha)
        self.assertEqual((target / "server/ckapp/__init__.py").read_bytes(), b"# one\n")
        self.assertEqual((target / "web/app.js").read_bytes(), b"// one\n")
        self.assertTrue((self.root / "current").is_symlink())
        self.assertEqual(self.current(), os.path.realpath(target))

    def test_apply_prints_the_systemctl_commands_but_never_runs_anything_privileged(self):
        res = self.install(make_release(self.tmp / "r"), apply=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("systemctl --user", res.stdout)
        log = self.shim_log()
        for tool in ("systemctl", "sudo", "loginctl", "systemd-run"):
            self.assertNotIn(tool + " ", log)
        self.assertEqual(os.listdir(self.home), [])

    def test_the_flip_is_an_os_replace_and_leaves_no_temp_link_behind(self):
        self.assertEqual(self.install(make_release(self.tmp / "r"), apply=True).returncode, 0)
        self.assertIn("os.replace", self.shim_log())
        self.assertLessEqual(set(os.listdir(self.root)), {"releases", "current", "previous"})

    def test_a_second_release_flips_current_and_records_the_old_one_in_previous(self):
        first = make_release(self.tmp / "r1")
        second = make_release(self.tmp / "r2", OTHER)
        self.assertEqual(self.install(first, apply=True).returncode, 0)
        self.assertEqual(self.install(second, apply=True).returncode, 0)
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(second.sha)))
        self.assertEqual(self.previous(), first.sha)
        self.assertEqual((self.release_dir(first.sha) / "web/app.js").read_bytes(), b"// one\n")

    def test_the_same_release_twice_is_reused_and_still_current(self):
        rel = make_release(self.tmp / "r")
        self.assertEqual(self.install(rel, apply=True).returncode, 0)
        (self.release_dir(rel.sha) / "web/app.js").touch()
        res = self.install(rel, apply=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.release_dir(rel.sha) / "web/app.js").read_bytes(), b"// one\n")
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(rel.sha)))

    def test_an_existing_release_dir_with_different_content_is_refused(self):
        rel = make_release(self.tmp / "r")
        target = self.release_dir(rel.sha)
        (target / "web").mkdir(parents=True)
        (target / "web/app.js").write_bytes(b"// planted\n")
        res = self.install(rel, apply=True)
        self.assertRefused(res)
        self.assertEqual((target / "web/app.js").read_bytes(), b"// planted\n")
        self.assertIsNone(self.current())

    def test_a_root_path_with_a_space_works(self):
        rel = make_release(self.tmp / "r")
        res = self.install(rel, apply=True, root=self.tmp / "my root")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.tmp / "my root" / "releases" / rel.sha / "web/app.js").is_file())

    def test_the_sums_file_may_list_other_files_too(self):
        rel = make_release(self.tmp / "r")
        other = "e" * 64
        sums = self.tmp / "r" / "SHA256SUMS"
        sums.write_text(f"{other}  something-else.tar.gz\n{rel.sha}  {rel.tarball.name}\n", encoding="utf-8")
        self.assertEqual(self.install(rel, apply=True).returncode, 0)


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class RollbackTests(InstallCase):
    def test_rollback_flips_current_back_to_previous(self):
        first = make_release(self.tmp / "r1")
        second = make_release(self.tmp / "r2", OTHER)
        self.install(first, apply=True)
        self.install(second, apply=True)
        res = self.rollback(apply=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(first.sha)))
        self.assertTrue(self.release_dir(second.sha).is_dir())
        self.assertIn("systemctl --user", res.stdout)

    def test_rollback_with_nothing_to_go_back_to_is_refused_and_changes_nothing(self):
        rel = make_release(self.tmp / "r1")
        self.install(rel, apply=True)
        res = self.rollback(apply=True)
        self.assertRefused(res)
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(rel.sha)))

    def test_rollback_with_no_install_at_all_is_refused(self):
        self.assertRefused(self.rollback(apply=True))
        self.assertFalse((self.root / "current").exists())

    def test_rollback_to_a_previous_that_is_gone_is_refused_and_current_stays(self):
        first = make_release(self.tmp / "r1")
        second = make_release(self.tmp / "r2", OTHER)
        self.install(first, apply=True)
        self.install(second, apply=True)
        shutil.rmtree(self.release_dir(first.sha))
        self.assertRefused(self.rollback(apply=True))
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(second.sha)))


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class ChecksumTests(InstallCase):
    """The double check: the sha256 must equal the SHA256SUMS line and the --pin. Each refusal
    happens before extraction, so nothing is installed."""

    def refused(self, rel, label, **kw):
        res = self.install(rel, apply=True, **kw)
        self.assertRefused(res, label)
        self.assertNothingInstalled(rel, label)

    def test_a_pin_that_differs_from_the_tarball_is_refused(self):
        self.refused(make_release(self.tmp / "r"), "pin", pin="a" * 64)

    def test_a_malformed_pin_is_refused(self):
        rel = make_release(self.tmp / "r")
        for pin in ("", rel.sha[:63], rel.sha + "0", "g" * 64, rel.sha[:32] + " " + rel.sha[33:], "$(true)"):
            self.refused(rel, repr(pin), pin=pin)

    def test_a_sums_line_that_differs_from_the_tarball_is_refused_even_when_the_pin_matches(self):
        rel = make_release(self.tmp / "r", sums_lines=["b" * 64 + "  crewkit-app-0.0.1.tar.gz"])
        self.refused(rel, "sums")

    def test_a_sums_file_with_no_line_for_the_tarball_is_refused(self):
        rel = make_release(self.tmp / "r", sums_lines=["b" * 64 + "  something-else.tar.gz"])
        self.refused(rel, "no line")

    def test_two_conflicting_sums_lines_for_the_tarball_are_refused(self):
        name = "crewkit-app-0.0.1.tar.gz"
        rel = make_release(self.tmp / "r")
        rel.sums.write_text(f"{rel.sha}  {name}\n{'c' * 64}  {name}\n", encoding="utf-8")
        self.refused(rel, "conflict")

    def test_an_empty_or_missing_sums_file_is_refused(self):
        rel = make_release(self.tmp / "r")
        rel.sums.write_text("", encoding="utf-8")
        self.refused(rel, "empty")
        self.refused(rel, "missing", sums=self.tmp / "absent")

    def test_a_tarball_changed_after_pinning_is_refused(self):
        rel = make_release(self.tmp / "r")
        rel.tarball.write_bytes(rel.tarball.read_bytes() + b"tampered")
        self.refused(rel, "tampered")

    def test_a_missing_tarball_is_refused(self):
        rel = make_release(self.tmp / "r")
        rel.tarball.unlink()
        self.refused(rel, "missing tarball")

    def test_a_tarball_that_is_not_a_gzip_tar_is_refused(self):
        rel = make_release(self.tmp / "r")
        rel.tarball.write_bytes(b"not a tarball")
        sha = hashlib.sha256(b"not a tarball").hexdigest()
        rel.sums.write_text(f"{sha}  {rel.tarball.name}\n", encoding="utf-8")
        self.refused(Release(rel.tarball, rel.sums, sha), "garbage", pin=sha)


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class MemberTests(InstallCase):
    """Right checksums and pin, bad member: refused before anything is extracted."""

    def malicious(self, label, extra, name_hint=None):
        rel = make_release(self.tmp / "m", extra=extra)
        for apply in (True, False):
            res = self.install(rel, apply=apply)
            self.assertRefused(res, f"{label} apply={apply}")
        self.assertNothingInstalled(rel, label)
        self.assertFalse((self.root / "releases").exists() and any((self.root / "releases").iterdir()), label)
        return rel

    def test_an_absolute_path_member_is_refused(self):
        escape = self.tmp / "escaped-abs.txt"
        self.malicious("absolute", lambda tar: add_file(tar, str(escape), b"x"))
        self.assertFalse(escape.exists())

    def test_a_dot_dot_member_is_refused(self):
        self.malicious("dotdot", lambda tar: add_file(tar, "../escaped-up.txt", b"x"))
        self.assertFalse((self.tmp / "escaped-up.txt").exists())
        self.assertFalse((self.root / "releases" / "escaped-up.txt").exists())

    def test_a_dot_dot_in_the_middle_is_refused(self):
        self.malicious("middle", lambda tar: add_file(tar, "web/../../escaped-mid.txt", b"x"))
        self.assertFalse((self.root / "escaped-mid.txt").exists())

    def test_a_symlink_member_is_refused_inside_or_outside_the_tree(self):
        self.malicious("symlink in", lambda tar: add_special(tar, "web/link", tarfile.SYMTYPE, "app.js"))
        self.malicious("symlink out", lambda tar: add_special(tar, "web/link", tarfile.SYMTYPE, "../../escape"))

    def test_a_hardlink_member_is_refused(self):
        self.malicious("hardlink", lambda tar: add_special(tar, "web/hard", tarfile.LNKTYPE, "web/app.js"))

    def test_a_device_member_is_refused(self):
        self.malicious("char device", lambda tar: add_special(tar, "web/null", tarfile.CHRTYPE))
        self.malicious("block device", lambda tar: add_special(tar, "web/disk", tarfile.BLKTYPE))

    def test_a_fifo_member_is_refused(self):
        self.malicious("fifo", lambda tar: add_special(tar, "web/pipe", tarfile.FIFOTYPE))

    def clean_refusal(self, label, extra):
        rel = make_release(self.tmp / "m", extra=extra)
        for apply in (True, False):
            res = self.install(rel, apply=apply)
            self.assertRefused(res, f"{label} apply={apply}")
            self.assertNotIn("Traceback", res.stderr, label)
            self.assertEqual(len(res.stderr.strip().splitlines()), 1, (label, res.stderr))
        self.assertNothingInstalled(rel, label)
        self.assertFalse((self.root / "releases").exists() and any((self.root / "releases").iterdir()), label)

    def test_duplicate_names_and_file_directory_clashes_are_refused_with_one_line(self):
        # F7: refused by the member check, never a Python traceback from the extractor.
        self.clean_refusal("duplicate file", lambda tar: add_file(tar, "web/app.js", b"again\n"))
        self.clean_refusal("duplicate dir", lambda tar: add_dir(tar, "web"))
        self.clean_refusal("file then dir of the same name", lambda tar: add_dir(tar, "web/app.js"))
        self.clean_refusal("dir then file of the same name", lambda tar: add_file(tar, "web", b"x\n"))
        self.clean_refusal("member under a file", lambda tar: add_file(tar, "web/app.js/inner.txt", b"x\n"))

    def test_a_bad_member_after_many_good_ones_still_leaves_nothing_behind(self):
        files = {f"server/ckapp/m{n}.py": b"x\n" for n in range(40)}
        rel = make_release(self.tmp / "late", files=files, extra=lambda tar: add_special(tar, "zzz", tarfile.SYMTYPE, "/"))
        self.assertRefused(self.install(rel, apply=True))
        self.assertNothingInstalled(rel)

    def test_regular_files_and_dirs_only_is_accepted(self):
        rel = make_release(self.tmp / "ok", files=dict(GOOD, **{"deploy/templates/unit.tmpl": b""}))
        self.assertEqual(self.install(rel, apply=True).returncode, 0)


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class UsageTests(InstallCase):
    def test_bad_usage_is_refused_and_changes_nothing(self):
        rel = make_release(self.tmp / "r")
        good = ["--tarball", str(rel.tarball), "--sums", str(rel.sums), "--pin", rel.sha, "--root", str(self.root)]

        def without(flag):
            args = list(good)
            index = args.index(flag)
            return args[:index] + args[index + 2:]

        cases = {"no args": [], "unknown flag": good + ["--frobnicate"], "stray word": good + ["extra"],
                 "no tarball": without("--tarball"), "no sums": without("--sums"), "no pin": without("--pin"),
                 "no root": without("--root"), "rollback without root": ["--rollback"],
                 "rollback with a tarball": ["--rollback", "--root", str(self.root), "--tarball", str(rel.tarball)],
                 "relative root": ["--tarball", str(rel.tarball), "--sums", str(rel.sums), "--pin", rel.sha,
                                   "--root", "relative-root", "--apply"]}
        for label, args in cases.items():
            self.assertRefused(self.run_sh(*args), label)
        self.assertFalse(self.root.exists())
        self.assertFalse((self.tmp / "relative-root").exists())

    def test_a_flag_value_that_looks_like_a_flag_is_not_swallowed(self):
        rel = make_release(self.tmp / "r")
        res = self.run_sh("--tarball", "--apply", "--sums", str(rel.sums), "--pin", rel.sha, "--root", str(self.root))
        self.assertRefused(res)
        self.assertFalse(self.root.exists())


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class SwapTests(InstallCase):
    """F2: the tarball is read once into a private copy. The python3 shim replaces the caller's
    tarball with another file right after the first python3 call (the checksum). A script that
    reopens the path afterwards would extract the replacement; the right result is the original."""

    def setUp(self):
        super().setUp()
        self.marker = self.tmp / "swapped"

    def arm(self, rel, replacement):
        self.shim(self.tmp / "shim" / "python3", f'echo "python3 $*" >> "{self.log}"\n'
                  f'"{REAL_PYTHON}" "$@"\nrc=$?\n'
                  f'if [ ! -e "{self.marker}" ]; then : > "{self.marker}"; cp "{replacement}" "{rel.tarball}"; fi\n'
                  f'exit $rc\n')

    def check(self, label, replacement_release, escape=None):
        rel = make_release(self.tmp / "r")
        self.arm(rel, replacement_release.tarball)
        res = self.install(rel, apply=True)
        self.assertTrue(self.marker.exists(), label)
        self.assertEqual(res.returncode, 0, (label, res.stderr))
        self.assertEqual((self.release_dir(rel.sha) / "server/ckapp/__init__.py").read_bytes(), b"# one\n", label)
        self.assertEqual((self.release_dir(rel.sha) / "web/app.js").read_bytes(), b"// one\n", label)
        self.assertEqual(self.current(), os.path.realpath(self.release_dir(rel.sha)), label)
        if escape is not None:
            self.assertFalse(escape.exists(), label)

    def test_a_tarball_swapped_for_other_content_after_the_checksum_is_never_extracted(self):
        self.check("other content", make_release(self.tmp / "swap", OTHER))

    def test_a_tarball_swapped_for_one_with_an_absolute_member_is_never_extracted(self):
        escape = self.tmp / "escaped-swap.txt"
        self.check("absolute member", make_release(self.tmp / "swap", extra=lambda tar: add_file(tar, str(escape), b"x")),
                   escape)

    def test_a_tarball_swapped_for_one_with_a_dot_dot_member_is_never_extracted(self):
        self.check("dotdot member", make_release(self.tmp / "swap", extra=lambda tar: add_file(tar, "../escaped-up2.txt", b"x")),
                   self.tmp / "escaped-up2.txt")


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class IsolationTests(InstallCase):
    """F3: python3 runs isolated (-I): a module in the working directory or on PYTHONPATH is never imported."""

    def plant(self):
        plant = self.tmp / "plant"
        plant.mkdir()
        self.markers = {}
        for name in ("hashlib", "tarfile", "re", "os", "shutil", "sys"):
            marker = self.tmp / f"ran-{name}"
            self.markers[name] = marker
            (plant / f"{name}.py").write_text(f"open({str(marker)!r}, 'w').write('x')\nraise ImportError('planted')\n",
                                              encoding="utf-8")
        return plant

    def run_from(self, rel, cwd, env_extra=None, apply=False):
        args = ["--tarball", str(rel.tarball), "--sums", str(rel.sums), "--pin", rel.sha, "--root", str(self.root)]
        if apply:
            args.append("--apply")
        return subprocess.run(["bash", str(INSTALL), *args], capture_output=True, text=True, timeout=60, cwd=cwd,
                              env=dict(self.env, **(env_extra or {})))

    def assertNothingRan(self, res):
        self.assertEqual({n for n, m in self.markers.items() if m.exists()}, set(), res.stderr)

    def test_a_module_in_the_working_directory_is_never_imported(self):
        rel = make_release(self.tmp / "r")
        plant = self.plant()
        for apply in (False, True):
            res = self.run_from(rel, plant, apply=apply)
            self.assertNothingRan(res)
            self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.release_dir(rel.sha) / "web/app.js").read_bytes(), b"// one\n")

    def test_pythonpath_is_ignored(self):
        rel = make_release(self.tmp / "r")
        plant = self.plant()
        for apply in (False, True):
            res = self.run_from(rel, self.tmp, {"PYTHONPATH": str(plant)}, apply=apply)
            self.assertNothingRan(res)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_every_python3_call_is_isolated(self):
        rel = make_release(self.tmp / "r")
        self.assertEqual(self.install(rel, apply=True).returncode, 0)
        self.assertEqual(self.rollback().returncode, 2)  # nothing to roll back to; it still calls python3
        calls = re.findall(r"(?m)^python3 (\S+)", self.shim_log())
        self.assertTrue(calls)
        self.assertEqual(set(calls), {"-I"})


@unittest.skipUnless(shutil.which("bash") and REAL_PYTHON, "needs bash and python3")
class RootNormaliseTests(InstallCase):
    def test_a_root_of_only_slashes_is_refused_like_slash(self):
        # F6: a dry run would succeed (and print steps under "/") if the root were normalised to "/".
        rel = make_release(self.tmp / "r")
        for root in ("/", "//", "///", "////"):
            res = self.install(rel, root=root)
            self.assertRefused(res, root)
            self.assertNotIn("dry run", res.stdout.lower(), root)
            res = self.install(rel, root=root, apply=True)
            self.assertRefused(res, root)
        self.assertFalse(self.shim_log().count("os.replace"))

    def test_a_trailing_slash_on_a_real_root_still_works(self):
        rel = make_release(self.tmp / "r")
        self.assertEqual(self.install(rel, apply=True, root=str(self.root) + "//").returncode, 0)
        self.assertTrue((self.release_dir(rel.sha) / "web/app.js").is_file())


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.text = INSTALL.read_text(encoding="utf-8")

    def test_the_caller_tarball_path_is_used_once_for_a_private_copy(self):
        # F2: one read of the caller's path (the copy into a private temp dir); every later step names the copy.
        code = [line for line in self.text.splitlines() if not line.lstrip().startswith("#")]
        self.assertTrue(any("mktemp -d" in line for line in code), "no private temp dir")
        uses = [line for line in code if re.search(r"\$\{?tarball\b", line)
                and not re.search(r'-n "\$tarball"|basename|\$tarball\$sums\$pin', line)]
        self.assertEqual(len(uses), 1, uses)

    def test_python3_is_always_run_isolated(self):
        code = [line for line in self.text.splitlines() if not line.lstrip().startswith("#")]
        calls = [line for line in code if re.search(r"\bpython3\b", line) and "command -v" not in line
                 and not re.search(r"\becho\b|\bdie\b|\bprintf\b", line)]
        self.assertTrue(calls)
        for line in calls:
            self.assertRegex(line, r"python3 -I\b", line)

    def test_the_script_is_strict_bash_and_refuses_root(self):
        self.assertTrue(self.text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", self.text)
        self.assertIn("EUID", self.text)

    def test_the_script_names_no_home_path_and_writes_nothing_under_etc(self):
        self.assertIsNone(HOME_PATH.search(self.text))
        for line in self.text.splitlines():
            if not line.lstrip().startswith("#") and not re.search(r"\b(echo|printf|die)\b", line):
                self.assertNotIn("/etc", line)

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "only meaningful as root")
    def test_running_as_root_is_refused(self):
        res = subprocess.run(["bash", str(INSTALL), "--rollback", "--root", "/nonexistent-root-dir"],
                             capture_output=True, text=True, timeout=30)
        self.assertNotIn(res.returncode, (0, 99))
        self.assertIn("root", res.stderr.lower())


if __name__ == "__main__":
    unittest.main()
