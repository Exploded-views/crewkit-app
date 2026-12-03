"""P1.5 section C: tools/release.py builds a deterministic tarball and a SHA256SUMS file.

The fixture repo is built in a temp dir, so the tests do not depend on the working tree; one test
also builds from the real repo. Red until tools/release.py is implemented.
"""
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

REPO = H.ROOT
VERSION = "0.1.0"
NAME = f"crewkit-app-{VERSION}.tar.gz"

_spec = importlib.util.spec_from_file_location("ck_release", REPO / "tools" / "release.py")
release = importlib.util.module_from_spec(_spec)
sys.modules["ck_release"] = release
_spec.loader.exec_module(release)

FILES = {  # path -> (content, source mode)
    "server/ckapp/__init__.py": (b'__version__ = "0.1.0"\n', 0o644),
    "server/ckapp/api.py": (b"# api\n", 0o600),
    "server/ckapp/collect/run.py": (b"# run\n", 0o775),
    "web/index.html": (b"<!doctype html>\n", 0o644),
    "web/app.js": (b"// app\n", 0o644),
    "schemas/v1/item.json": (b"{}\n", 0o644),
    "deploy/install.sh": (b"#!/usr/bin/env bash\n", 0o700),
    "deploy/deploy.example.toml": (b"# example\n", 0o644),
    "deploy/templates/unit.tmpl": (b"", 0o644),
    "LICENSE": (b"license text\n", 0o644),
    "status.example.toml": (b"# example\n", 0o644),
}
NOT_SHIPPED = {  # present in the repo, absent from the tarball
    "server/ckapp/__pycache__/api.cpython-312.pyc": b"\x00pyc",
    "server/ckapp/collect/__pycache__/run.cpython-312.pyc": b"\x00pyc",
    "server/notes.txt": b"x",
    "web/test/view.test.mjs": b"// test\n",
    "README.md": b"# readme\n",
    "portfolio.example.toml": b"# other\n",
    "tests/test_x.py": b"# test\n",
    "tools/release.py": b"# tool\n",
    "docs/api-v1.md": b"# doc\n",
    ".github/workflows/ci.yml": b"name: ci\n",
    ".gitignore": b"*.pyc\n",
}
DIRS = {"server", "server/ckapp", "server/ckapp/collect", "web", "schemas", "schemas/v1", "deploy", "deploy/templates"}
EXPECTED = set(FILES) | DIRS


GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")


def git(repo, *args) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


def commit_all(repo) -> None:
    """Make repo a git repository (once) and commit everything not ignored: the release builds tracked files only."""
    if not (Path(repo) / ".git").exists():
        git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "fixture")


def make_repo(root, files=FILES, skip=NOT_SHIPPED) -> Path:
    root = Path(root)
    for index, (name, (data, mode)) in enumerate(files.items()):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
        os.utime(path, (1_700_000_000 + index * 977, 1_700_000_000 + index * 977))
    for name, data in skip.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@unittest.skipUnless(shutil.which("git"), "needs git")
class ReleaseCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = make_repo(self.tmp / "repo")
        commit_all(self.repo)

    def build(self, repo=None, out="out", version=VERSION):
        return release.build(repo or self.repo, self.tmp / out, version)

    def members(self, tarball):
        with tarfile.open(tarball, "r:gz") as tar:
            return tar.getmembers()


class ContentTests(ReleaseCase):
    def test_the_tarball_holds_exactly_the_allow_list_with_sorted_names(self):
        tarball, _ = self.build()
        names = [m.name for m in self.members(tarball)]
        self.assertEqual(set(names), EXPECTED)
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(names, sorted(names))

    def test_every_member_has_zeroed_metadata_and_the_fixed_modes(self):
        tarball, _ = self.build()
        for member in self.members(tarball):
            self.assertEqual((member.mtime, member.uid, member.gid), (0, 0, 0), member.name)
            self.assertEqual((member.uname, member.gname), ("", ""), member.name)
            self.assertTrue(member.isreg() or member.isdir(), member.name)
            want = 0o755 if member.isdir() or member.name == "deploy/install.sh" else 0o644
            self.assertEqual(member.mode & 0o7777, want, member.name)

    def test_file_bytes_equal_the_source(self):
        tarball, _ = self.build()
        with tarfile.open(tarball, "r:gz") as tar:
            for name, (data, _mode) in FILES.items():
                self.assertEqual(tar.extractfile(name).read(), data, name)

    def test_names_are_relative_with_no_dot_dot(self):
        tarball, _ = self.build()
        for member in self.members(tarball):
            self.assertFalse(member.name.startswith(("/", "./")), member.name)
            self.assertNotIn("..", member.name.split("/"), member.name)

    def test_a_link_in_the_source_never_becomes_a_link_member(self):
        os.symlink("api.py", self.repo / "server/ckapp/alias.py")
        os.link(self.repo / "server/ckapp/api.py", self.repo / "server/ckapp/twin.py")
        commit_all(self.repo)
        try:
            tarball, _ = self.build()
        except ValueError:
            return  # refusing a symlink is as safe as skipping it
        for member in self.members(tarball):
            self.assertFalse(member.issym() or member.islnk(), member.name)
        with tarfile.open(tarball, "r:gz") as tar:
            self.assertEqual(tar.extractfile("server/ckapp/twin.py").read(), b"# api\n")


class DeterminismTests(ReleaseCase):
    def test_the_gzip_header_has_no_time_and_no_file_name(self):
        tarball, _ = self.build()
        head = tarball.read_bytes()[:10]
        self.assertEqual(head[:2], b"\x1f\x8b")
        self.assertEqual(head[3] & 0x08, 0, "FNAME flag set")
        self.assertEqual(head[4:8], b"\x00\x00\x00\x00", "gzip mtime is not 0")

    def test_two_builds_of_the_same_tree_are_byte_identical(self):
        one, sums_one = self.build(out="one")
        two, sums_two = self.build(out="two")
        self.assertEqual(one.read_bytes(), two.read_bytes())
        self.assertEqual(sums_one.read_bytes(), sums_two.read_bytes())

    def test_a_copy_with_other_mtimes_and_creation_order_gives_the_same_bytes(self):
        one, _ = self.build(out="one")
        other = self.tmp / "other"
        other.mkdir()
        for name in reversed(sorted(FILES)):
            src = self.repo / name
            dst = other / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            dst.chmod(0o666)
            os.utime(dst, (1_800_000_000, 1_800_000_000))
        commit_all(other)
        two, _ = self.build(repo=other, out="two")
        self.assertEqual(one.read_bytes(), two.read_bytes())

    def test_a_changed_file_changes_the_bytes(self):
        one, _ = self.build(out="one")
        (self.repo / "web/app.js").write_bytes(b"// changed\n")
        commit_all(self.repo)
        two, _ = self.build(out="two")
        self.assertNotEqual(one.read_bytes(), two.read_bytes())

    def test_an_uncommitted_edit_to_a_shipped_file_is_not_shipped(self):
        # F2: the release reads blobs from HEAD, so a dirty checkout cannot leak edits.
        before, _ = self.build(out="before")
        (self.repo / "deploy/deploy.example.toml").write_bytes(b'hostname = "real-host.invalid"\n')
        (self.repo / "web/app.js").write_bytes(b"// dirty\n")
        self.assertIn("deploy/deploy.example.toml", git(self.repo, "status", "--porcelain"))
        try:
            after, _ = self.build(out="after")
        except ValueError:
            return
        with tarfile.open(after, "r:gz") as tar:
            self.assertEqual(tar.extractfile("deploy/deploy.example.toml").read(), FILES["deploy/deploy.example.toml"][0])
            self.assertEqual(tar.extractfile("web/app.js").read(), FILES["web/app.js"][0])
        self.assertNotIn(b"real-host.invalid", gzip_bytes(after))
        self.assertEqual(before.read_bytes(), after.read_bytes())

    def test_the_unshipped_files_do_not_change_the_bytes(self):
        one, _ = self.build(out="one")
        (self.repo / "README.md").write_bytes(b"# changed\n")
        (self.repo / "web/test/view.test.mjs").write_bytes(b"// changed\n")
        commit_all(self.repo)
        two, _ = self.build(out="two")
        self.assertEqual(one.read_bytes(), two.read_bytes())


class TrackedOnlyTests(ReleaseCase):
    """F5: only git-tracked files are shipped. A build that refuses a tree with untracked files is
    as safe as one that leaves them out, so each test accepts a ValueError."""

    UNTRACKED = ("deploy/deploy.toml", "deploy/.DS_Store", ".DS_Store", "web/.DS_Store", "server/ckapp/scratch.py",
                 "server/ckapp/collect/.DS_Store", "schemas/v1/draft.json", "deploy/templates/rendered.yml",
                 "LICENSE.bak")

    def plant(self):
        for name in self.UNTRACKED:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"host = \"real-host.invalid\"\n")

    def test_untracked_files_are_not_shipped(self):
        before, _ = self.build(out="before")
        self.plant()
        self.assertEqual(sorted(git(self.repo, "ls-files", "--others", "--exclude-standard").split()),
                         sorted(n for n in self.UNTRACKED))
        try:
            after, _ = self.build(out="after")
        except ValueError:
            return
        names = {m.name for m in self.members(after)}
        self.assertEqual(names, EXPECTED)
        for name in self.UNTRACKED:
            self.assertNotIn(name, names)
        self.assertEqual(before.read_bytes(), after.read_bytes())

    def test_an_untracked_deploy_toml_never_reaches_the_tarball_bytes(self):
        self.plant()
        try:
            tarball, _ = self.build()
        except ValueError:
            return
        self.assertNotIn(b"real-host.invalid", gzip_bytes(tarball))

    def test_a_tracked_file_added_later_is_shipped_once_committed(self):
        path = self.repo / "deploy" / "templates" / "extra.tmpl"
        path.write_bytes(b"x\n")
        commit_all(self.repo)
        tarball, _ = self.build()
        self.assertIn("deploy/templates/extra.tmpl", {m.name for m in self.members(tarball)})

    def test_an_ignored_file_is_not_shipped(self):
        (self.repo / ".gitignore").write_bytes(b"*.pyc\nsecret.txt\n")
        (self.repo / "deploy" / "secret.txt").write_bytes(b"s\n")
        commit_all(self.repo)
        tarball, _ = self.build()
        self.assertNotIn("deploy/secret.txt", {m.name for m in self.members(tarball)})


def gzip_bytes(tarball) -> bytes:
    import gzip
    return gzip.decompress(Path(tarball).read_bytes())


class OutputTests(ReleaseCase):
    def test_the_output_is_the_named_tarball_and_a_sha256sum_line(self):
        tarball, sums = self.build()
        self.assertEqual((tarball.name, sums.name), (NAME, "SHA256SUMS"))
        self.assertEqual(sorted(p.name for p in (self.tmp / "out").iterdir()), ["SHA256SUMS", NAME])
        digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
        self.assertEqual(sums.read_text(encoding="utf-8"), f"{digest}  {NAME}\n")

    @unittest.skipUnless(shutil.which("sha256sum"), "sha256sum is not available")
    def test_sha256sum_check_passes(self):
        _, sums = self.build()
        res = subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=sums.parent, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_a_bad_version_is_refused_and_writes_nothing(self):
        for version in ("", "../evil", "1.0.0/../x", "a b", "1.0.0\n", "v", "1.0.0;x", "x" * 100):
            with self.assertRaises(ValueError, msg=repr(version)):
                release.build(self.repo, self.tmp / "bad", version)
            self.assertFalse((self.tmp / "bad").exists() and any((self.tmp / "bad").iterdir()), repr(version))

    def test_good_versions_are_accepted(self):
        for version in ("0.1.0", "10.20.30", "1.2.3-rc1"):
            tarball, _ = self.build(out="v" + version, version=version)
            self.assertEqual(tarball.name, f"crewkit-app-{version}.tar.gz")


class CliTests(ReleaseCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(REPO / "tools" / "release.py"), *args], capture_output=True,
                              text=True, timeout=60, cwd=self.tmp)

    def test_the_cli_builds_from_a_repo_dir(self):
        res = self.run_cli("--version", VERSION, "--out", str(self.tmp / "cli"), "--repo", str(self.repo))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(sorted(p.name for p in (self.tmp / "cli").iterdir()), ["SHA256SUMS", NAME])
        self.assertEqual((self.tmp / "cli" / NAME).read_bytes(), self.build(out="api")[0].read_bytes())

    def test_a_bad_version_exits_2_with_one_line_and_no_files(self):
        res = self.run_cli("--version", "../evil", "--out", str(self.tmp / "cli"), "--repo", str(self.repo))
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        self.assertFalse((self.tmp / "cli").exists() and any((self.tmp / "cli").iterdir()))


@unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists(), "needs git and a git checkout")
class RealRepoTests(unittest.TestCase):
    def test_the_real_tree_builds_a_release_with_the_expected_files_and_none_of_the_rest(self):
        with tempfile.TemporaryDirectory() as out:
            tarball, _ = release.build(REPO, out, "0.0.1")
            with tarfile.open(tarball, "r:gz") as tar:
                names = tar.getnames()
                modes = {m.name: m.mode & 0o7777 for m in tar.getmembers()}
        for want in ("server/ckapp/api.py", "server/ckapp/__main__.py", "web/app.js", "web/index.html",
                     "schemas/v1/item.json", "deploy/install.sh", "LICENSE", "status.example.toml"):
            self.assertIn(want, names)
        self.assertEqual(modes["deploy/install.sh"], 0o755)
        for name in names:
            top = name.split("/")[0]
            self.assertIn(top, {"server", "web", "schemas", "deploy", "LICENSE", "status.example.toml"}, name)
            self.assertNotIn("__pycache__", name)
            self.assertFalse(name.endswith(".pyc"), name)
            self.assertFalse(name.startswith("web/test"), name)
            self.assertTrue(not name.startswith("server/") or name == "server" or name.startswith("server/ckapp"), name)


@unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists(), "needs git and a git checkout")
class RealRepoTrackedTests(unittest.TestCase):
    def test_every_shipped_file_is_tracked_by_git(self):
        out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], check=True, capture_output=True,
                             env=GIT_ENV).stdout.decode("utf-8")
        tracked = {n for n in out.split("\0") if n}
        with tempfile.TemporaryDirectory() as tmp:
            tarball, _ = release.build(REPO, tmp, "0.0.1")
            with tarfile.open(tarball, "r:gz") as tar:
                files = [m.name for m in tar.getmembers() if m.isreg()]
        self.assertTrue(files)
        self.assertEqual([n for n in files if n not in tracked], [])


class EndToEndTests(ReleaseCase):
    @unittest.skipUnless(shutil.which("bash") and shutil.which("sha256sum") and hasattr(os, "geteuid") and os.geteuid() != 0,
                         "needs bash, sha256sum and a non-root user")
    def test_a_built_release_installs_with_install_sh(self):
        tarball, sums = self.build()
        pin = hashlib.sha256(tarball.read_bytes()).hexdigest()
        root = self.tmp / "root"
        res = subprocess.run(["bash", str(REPO / "deploy" / "install.sh"), "--tarball", str(tarball), "--sums", str(sums),
                              "--pin", pin, "--root", str(root), "--apply"], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((root / "releases" / pin / "server/ckapp/api.py").read_bytes(), b"# api\n")
        self.assertEqual(os.path.realpath(root / "current"), os.path.realpath(root / "releases" / pin))


if __name__ == "__main__":
    unittest.main()
