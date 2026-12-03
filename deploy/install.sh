#!/usr/bin/env bash
# install.sh: install a crewkit-app release tarball under a root directory, or roll back.
#
#   install.sh --tarball FILE --sums FILE --pin SHA256 --root DIR [--apply]
#   install.sh --rollback --root DIR [--apply]
#
# A dry run is the default: it checks everything, prints each step and changes nothing.
# --apply does the steps. The tarball is checked twice (its SHA256SUMS line and --pin must both
# equal its sha256) and every member is checked before anything is extracted. The release goes
# into <root>/releases/<sha256>/ and <root>/current is flipped to it with an atomic rename; the
# old target is kept as <root>/previous. This script refuses to run as root and never starts or
# stops a service: it prints the user-service commands for the host operator to run.
set -euo pipefail

die() {
  echo "install.sh: $*" >&2
  exit 2
}

if [ "$EUID" -eq 0 ]; then
  die "refusing to run as root; run it as the service user"
fi

need_value() {
  if [ "$#" -lt 2 ] || [[ "$2" == -* ]]; then
    die "$1 needs a value"
  fi
}

mode=install
apply=0
tarball=""
sums=""
pin=""
root=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --tarball) need_value "$@"; tarball=$2; shift 2 ;;
    --sums) need_value "$@"; sums=$2; shift 2 ;;
    --pin) need_value "$@"; pin=$2; shift 2 ;;
    --root) need_value "$@"; root=$2; shift 2 ;;
    --apply) apply=1; shift ;;
    --rollback) mode=rollback; shift ;;
    *) die "unknown argument; usage: --tarball F --sums F --pin SHA --root DIR [--apply] | --rollback --root DIR [--apply]" ;;
  esac
done

case $root in
  /*) ;;
  *) die "--root must be an absolute path" ;;
esac
root=${root%/}
[ -n "$root" ] || die "--root must not be /"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

# Each helper is a small python3 program; it prints one line on a refusal and exits 1.
IFS= read -r -d '' HASH_PY <<'PY' || true
import hashlib, sys
digest = hashlib.sha256()
try:
    with open(sys.argv[1], "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
except OSError:
    print("install.sh: cannot read the tarball", file=sys.stderr)
    sys.exit(1)
print(digest.hexdigest())
PY

IFS= read -r -d '' SUMS_PY <<'PY' || true
import re, sys
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        text = handle.read()
except (OSError, UnicodeError):
    print("install.sh: cannot read the SHA256SUMS file", file=sys.stderr)
    sys.exit(1)
found = set()
for line in text.splitlines():
    match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
    if match and match.group(2) == sys.argv[2]:
        found.add(match.group(1))
if len(found) != 1:
    print("install.sh: SHA256SUMS has no single checksum for the tarball", file=sys.stderr)
    sys.exit(1)
print(found.pop())
PY

IFS= read -r -d '' MEMBERS_PY <<'PY' || true
import sys, tarfile
try:
    with tarfile.open(sys.argv[1], "r:gz") as tar:
        members = tar.getmembers()
except Exception:
    print("install.sh: the tarball is not a readable gzip tar", file=sys.stderr)
    sys.exit(1)
if not members:
    print("install.sh: the tarball is empty", file=sys.stderr)
    sys.exit(1)
for member in members:
    name = member.name
    if (not (member.isreg() or member.isdir()) or not name or name.startswith("/")
            or ".." in name.split("/") or "\0" in name):
        print("install.sh: the tarball has a member that is not a regular file or directory "
              "with a safe relative name", file=sys.stderr)
        sys.exit(1)
PY

IFS= read -r -d '' EXTRACT_PY <<'PY' || true
import os, shutil, sys, tarfile
tarball, dest = sys.argv[1], sys.argv[2]
os.makedirs(dest)
with tarfile.open(tarball, "r:gz") as tar:
    for member in tar.getmembers():
        path = os.path.join(dest, member.name)
        if member.isdir():
            os.makedirs(path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(path, flags, 0o644), "wb") as out:
            shutil.copyfileobj(tar.extractfile(member), out)
        os.chmod(path, 0o755 if member.mode & 0o111 else 0o644)
for here, _names, _files in os.walk(dest):
    os.chmod(here, 0o755)
PY

IFS= read -r -d '' PLACE_PY <<'PY' || true
import os, sys

def tree(base):
    dirs, files = set(), {}
    for here, names, plain in os.walk(base):
        dirs.add(os.path.relpath(here, base))
        for name in names + plain:
            path = os.path.join(here, name)
            rel = os.path.relpath(path, base)
            if os.path.islink(path):
                files[rel] = ("link", os.readlink(path))
            elif os.path.isfile(path):
                with open(path, "rb") as handle:
                    files[rel] = ("file", handle.read())
    return dirs, files

tmp, target = sys.argv[1], sys.argv[2]
if os.path.lexists(target):
    try:
        same = tree(tmp) == tree(target)
    except OSError:
        same = False
    if not same:
        print("install.sh: the release directory exists with different content", file=sys.stderr)
        sys.exit(1)
    print("  the release directory is already there with the same content")
else:
    os.rename(tmp, target)
    print("  extracted the release")
PY

IFS= read -r -d '' PREV_PY <<'PY' || true
import os, re, sys
root = sys.argv[1]
try:
    link = os.readlink(os.path.join(root, "previous"))
except OSError:
    print("install.sh: there is no previous release to roll back to", file=sys.stderr)
    sys.exit(1)
parent, name = os.path.split(link)
if (re.fullmatch(r"[0-9a-f]{64}", name) is None or os.path.basename(parent.rstrip("/")) != "releases"
        or not os.path.isdir(os.path.join(root, "releases", name))):
    print("install.sh: the previous release is not usable", file=sys.stderr)
    sys.exit(1)
print(name)
PY

IFS= read -r -d '' FLIP_PY <<'PY' || true
import os, sys
root, sha = sys.argv[1], sys.argv[2]
current, previous = os.path.join(root, "current"), os.path.join(root, "previous")
relative = os.path.join("releases", sha)
new = os.path.join(root, relative)
if not os.path.isdir(new):
    print("install.sh: the release directory is missing", file=sys.stderr)
    sys.exit(1)

def link(target, name, temp):
    if os.path.lexists(temp):
        os.unlink(temp)
    os.symlink(target, temp)
    os.replace(temp, name)

if os.path.lexists(current):
    if not os.path.islink(current):
        print("install.sh: current is not a link", file=sys.stderr)
        sys.exit(1)
    if os.path.realpath(current) == os.path.realpath(new):
        print("  current already points at the release")
        sys.exit(0)
    link(os.readlink(current), previous, os.path.join(root, ".previous.tmp"))
link(relative, current, os.path.join(root, ".current.tmp"))
print("  current now points at the release")
PY

py() {
  local code=$1
  shift
  python3 -c "$code" "$@" </dev/null
}

print_next() {
  echo "Next steps for the host operator (this script never runs them):"
  echo "  systemctl --user daemon-reload"
  echo "  systemctl --user restart crewkit-status-api.service"
}

if [ "$mode" = rollback ]; then
  [ -z "$tarball$sums$pin" ] || die "--rollback takes only --root and --apply"
  prev=$(py "$PREV_PY" "$root") || exit 2
  if [ "$apply" -eq 0 ]; then
    echo "install.sh: dry run, nothing is changed (add --apply to roll back)"
    echo "  step: point $root/current back at releases/$prev"
    exit 0
  fi
  echo "install.sh: rolling back to $prev"
  py "$FLIP_PY" "$root" "$prev" || exit 2
  print_next
  exit 0
fi

[ -n "$tarball" ] || die "--tarball is required"
[ -n "$sums" ] || die "--sums is required"
[ -n "$pin" ] || die "--pin is required"
[[ $pin =~ ^[0-9a-f]{64}$ ]] || die "--pin must be 64 lowercase hex characters"

actual=$(py "$HASH_PY" "$tarball") || exit 2
listed=$(py "$SUMS_PY" "$sums" "$(basename -- "$tarball")") || exit 2
[ "$actual" = "$listed" ] || die "the tarball does not match its SHA256SUMS line"
[ "$actual" = "$pin" ] || die "the tarball does not match --pin"
py "$MEMBERS_PY" "$tarball" || exit 2

if [ "$apply" -eq 0 ]; then
  echo "install.sh: dry run, nothing is changed (add --apply to install)"
  echo "  checked: sha256 $actual matches its SHA256SUMS line and --pin"
  echo "  checked: every tarball member is a regular file or directory with a safe name"
  echo "  step: extract into $root/releases/$actual"
  echo "  step: point $root/current at releases/$actual and record the old target in $root/previous"
  exit 0
fi

echo "install.sh: installing $actual under $root"
mkdir -p -- "$root/releases"
tmp="$root/releases/.extract-$actual"
rm -rf -- "$tmp"
trap 'rm -rf -- "$tmp"' EXIT
py "$EXTRACT_PY" "$tarball" "$tmp" || exit 2
py "$PLACE_PY" "$tmp" "$root/releases/$actual" || exit 2
py "$FLIP_PY" "$root" "$actual" || exit 2
print_next
