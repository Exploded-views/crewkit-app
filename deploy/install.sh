#!/usr/bin/env bash
# install.sh: install a crewkit-app release tarball under a root directory, or roll back.
#
#   install.sh --tarball FILE --sums FILE --pin SHA256 --root DIR [--apply]
#   install.sh --rollback --root DIR [--apply]
#
# A dry run is the default: it checks everything, prints each step and changes nothing.
# --apply does the steps. The tarball is checked twice (its SHA256SUMS line and --pin must both
# equal its sha256) and every member is checked before anything is extracted; the tarball is copied
# once into a private temp dir and all checks and the extraction run in one isolated python
# process. The release goes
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
while [[ $root == */ ]]; do
  root=${root%/}
done
[ -n "$root" ] || die "--root must not be /"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

# Each helper is a small isolated python program; it prints one line on a refusal and exits 1.
# VERIFY_PY does every check and the extraction in ONE process over ONE open file object: the
# sha256, the SHA256SUMS line, the pin, the member rules and (with a destination) the extraction,
# which re-checks each member and keeps every resolved path under the destination.
IFS= read -r -d '' VERIFY_PY <<'PY' || true
import hashlib, os, re, shutil, sys, tarfile, zlib

copy, sums_path, listed_name, pin, dest = sys.argv[1:6]


def refuse(why):
    print("install.sh: " + why, file=sys.stderr)
    sys.exit(1)


def parts_of(member):
    name = member.name
    if (not (member.isreg() or member.isdir()) or not name or "\0" in name or name.startswith("/")
            or any(part in ("", ".", "..") for part in name.split("/"))):
        refuse("the tarball has a member that is not a regular file or directory "
               "with a safe relative name")
    return name.split("/")


def listed_sum():
    try:
        with open(sums_path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeError):
        refuse("cannot read the SHA256SUMS file")
    found = set()
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        if match and match.group(2) == listed_name:
            found.add(match.group(1))
    if len(found) != 1:
        refuse("SHA256SUMS has no single checksum for the tarball")
    return found.pop()


def check_members(members):
    if not members:
        refuse("the tarball is empty")
    explicit, files, implied = set(), set(), set()
    for member in members:
        parts = parts_of(member)
        name = "/".join(parts)
        if name in explicit or (not member.isdir() and name in implied):
            refuse("the tarball has a duplicate or clashing member name")
        for count in range(1, len(parts)):
            prefix = "/".join(parts[:count])
            if prefix in files:
                refuse("the tarball has a duplicate or clashing member name")
            implied.add(prefix)
        explicit.add(name)
        if not member.isdir():
            files.add(name)


def extract(tar, members):
    try:
        os.makedirs(dest)
    except OSError:
        refuse("cannot create the extraction directory")
    base = os.path.realpath(dest)
    for member in members:
        parts = parts_of(member)
        path = os.path.join(base, *parts)
        if os.path.commonpath([base, os.path.realpath(path)]) != base or path == base:
            refuse("a tarball member would land outside the release directory")
        if member.isdir():
            os.makedirs(path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(path, flags, 0o644), "wb") as out:
            shutil.copyfileobj(tar.extractfile(member), out)
        os.chmod(path, 0o755 if member.mode & 0o111 else 0o644)
    for here, _names, _files in os.walk(base):
        os.chmod(here, 0o755)


try:
    with open(copy, "rb") as handle:
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        actual = digest.hexdigest()
        if actual != listed_sum():
            refuse("the tarball does not match its SHA256SUMS line")
        if actual != pin:
            refuse("the tarball does not match --pin")
        handle.seek(0)
        try:
            tar = tarfile.open(fileobj=handle, mode="r:gz")
            members = tar.getmembers()
        except Exception:
            refuse("the tarball is not a readable gzip tar")
        check_members(members)
        if dest:
            extract(tar, members)
except (OSError, EOFError, tarfile.TarError, ValueError, zlib.error):
    refuse("cannot read or extract the tarball")
print(actual)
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
  python3 -I -c "$code" "$@" </dev/null
}

work=""
tmp=""
cleanup() {
  [ -z "$work" ] || rm -rf -- "$work"
  [ -z "$tmp" ] || rm -rf -- "$tmp"
}
trap cleanup EXIT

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

# Copy the caller's tarball once into a private directory; every later step reads the copy.
work=$(mktemp -d) || die "cannot make a private temp directory"
chmod 700 "$work"
cp -- "$tarball" "$work/release.tar.gz" 2>/dev/null || die "cannot read the tarball"
name=$(basename -- "$tarball")
dest=""
if [ "$apply" -eq 1 ]; then
  tmp="$root/releases/.extract-$pin"
  rm -rf -- "$tmp"
  dest=$tmp
fi
actual=$(py "$VERIFY_PY" "$work/release.tar.gz" "$sums" "$name" "$pin" "$dest") || exit 2

if [ "$apply" -eq 0 ]; then
  echo "install.sh: dry run, nothing is changed (add --apply to install)"
  echo "  checked: sha256 $actual matches its SHA256SUMS line and --pin"
  echo "  checked: every tarball member is a regular file or directory with a safe name"
  echo "  step: extract into $root/releases/$actual"
  echo "  step: point $root/current at releases/$actual and record the old target in $root/previous"
  exit 0
fi

echo "install.sh: installing $actual under $root"
py "$PLACE_PY" "$tmp" "$root/releases/$actual" || exit 2
py "$FLIP_PY" "$root" "$actual" || exit 2
print_next
