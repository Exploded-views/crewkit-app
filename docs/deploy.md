# Deploying crewkit-app

This is the deploy path: files only. Nothing here touches a host by itself. The release is a
tarball built from this repository, checked twice, extracted under one root directory and run as a
systemd user service behind a reverse proxy, so the server side is Linux only. All names,
addresses and paths below are placeholders (`example.invalid`, documentation addresses,
`/srv/crewkit-app`); replace every one for your host.

## 1. Render the unit and the proxy file

Copy `deploy/deploy.example.toml`, edit every value, then render:

    python3 deploy/render.py --config deploy.toml --out rendered

This writes `rendered/crewkit-status-api.service` (a systemd user unit) and
`rendered/traefik/crewkit-status.yml` (a Traefik file-provider config). Every value is checked
before any text is made; on a refusal nothing is written and one line is printed (exit 2).

Also pass the server config, so the render refuses a config that does not fit the hardened unit:

    python3 deploy/render.py --config deploy.toml --out rendered --server-config status.toml

The server config (`status.example.toml` is the template) must have:

- `db_path`, `tokens_path` and `enrol_path`: absolute paths under `state_dir`. The unit makes
  everything else read-only (`ProtectSystem=strict`, and `WorkingDirectory` is replaced on every
  release), and enrolment burns its code file in the enrol file's directory, so that directory
  must be writable.
- `web_dir`: `<install_root>/current/web`.
- `bind_host` and `port`: equal to the deploy toml's `bind_host` and `port` (the proxy URL uses them).

- `install_root`, `state_dir`, `config_path`: plain absolute paths.
- `bind_host`: a literal IP address that is not a wildcard (never `0.0.0.0` or `::`). `port`: 1024 to 65535.
- `hostname`: a plain DNS name, no wildcard. `entrypoint`: a lowercase name; a name containing `tunnel` is refused.
- `allow_cidrs`: the networks the proxy lets in. Each must be a private network (RFC 1918, the shared CGNAT range `100.64.0.0/10` such as Tailscale uses, a `fd00::/8` style range or a documentation range), no broader than /8 (IPv4) or /32 (IPv6), and must not overlap `::ffff:0:0/96`; a default route (`0.0.0.0/0`, `::/0`) is refused.
- `tls` and, only with `tls`, `cert_resolver`.

The unit sets `PYTHONDONTWRITEBYTECODE=1` (the release directory is read-only) and runs `/usr/bin/python3`, which must be Python 3.11 or later (the server needs `tomllib`). It runs `python3 -m ckapp --config <config_path>` with a 64 MB memory cap, a 20% CPU quota,
no new privileges, a private tmp, a read-only home and write access to `state_dir` only. The proxy
file adds an allow-list for `allow_cidrs` and the same security headers the API sends.

## 2. Build the release

    python3 tools/release.py --version 1.2.3 --out dist

This writes `dist/crewkit-app-1.2.3.tar.gz` and `dist/SHA256SUMS`. The tarball is deterministic:
the same tree gives the same bytes. The release builds from the committed tree (git HEAD): names and bytes both come from the commit, so uncommitted edits and untracked files are never shipped. The bytes are identical only on the same zlib and Python build (gzip output can differ between zlib builds), so compare tarballs only when built with the same toolchain; the `--pin` is the sha256 of the one tarball you install. CI builds it and runs `sha256sum -c SHA256SUMS` on every change.
Record the sha256 of the tarball out of band; it is the `--pin` for the install.

## 3. Install: dry run first, then --apply

    deploy/install.sh --tarball dist/crewkit-app-1.2.3.tar.gz --sums dist/SHA256SUMS \
        --pin <sha256 of the tarball> --root /srv/crewkit-app

Run it as the service user, never as root (it refuses). Without `--apply` it is a dry run: it checks
the tarball against its `SHA256SUMS` line and against `--pin`, checks that every member is a regular
file or directory with a safe, unique relative name, prints each step and changes nothing. Repeat the same
command with `--apply` to do it:

    deploy/install.sh --tarball ... --sums ... --pin ... --root /srv/crewkit-app --apply

It extracts into `<root>/releases/<sha256>/` (an existing directory with different content is
refused), flips `<root>/current` to it with an atomic rename and keeps the old target as
`<root>/previous`. It never runs `systemctl` or `sudo` and never writes outside `--root`; it prints
the `systemctl --user` commands for the host operator.

## 4. Roll back

    deploy/install.sh --rollback --root /srv/crewkit-app            # dry run
    deploy/install.sh --rollback --root /srv/crewkit-app --apply

This flips `current` back to `previous` (and records the release it left as the new `previous`).
It is refused when there is no previous release or its directory is gone. Restart the unit after a
rollback, with the command the script prints.

## What the host operator does

These steps need the host and are not done by any script in this repository:

1. Enable lingering for the service user, so the user service runs without a login.
2. Place the rendered `traefik/crewkit-status.yml` in the proxy's file-provider directory.
3. Check the cgroup limits work for user units on that host (`MemoryMax` and `CPUQuota` need the memory and cpu controllers delegated to the user).
4. Create the token file and the enrolment file with mode 0600, owned by the service user, at the paths named in the server config.
5. Put the rendered unit in the service user's systemd directory, run `install.sh` (dry run, then `--apply`), then run the printed `systemctl --user` commands.
6. Enable and start the unit: `systemctl --user enable --now crewkit-status-api.service`.

## Run the collector

The collector reads each crew's outbox files, folds them, fetches GitHub and posts one feed per
client to the API's ingest route. Copy `portfolio.example.toml` to a private file and edit every
value (the codenames and paths in it are placeholders), then run it from the `server/` directory
of a checkout, giving the file's path:

    python3 -m ckapp.collect.run --portfolio /path/to/portfolio.toml --dry-run
    python3 -m ckapp.collect.run --portfolio /path/to/portfolio.toml

`--dry-run` reads and folds but writes nothing and posts nothing; it prints one JSON object with
the item and open counts for each client. A real run keeps its cursors and caches in the directory set by
`dir` under `[state]` in the portfolio file, and exits 0 when every post was stored (204) or
stale (409), else 1.

To run it on a schedule, `collectors/launchd/status-collect.plist.example` is a macOS launchd
agent that runs the same command every 15 minutes (`StartInterval` 900); fill in its
`__PYTHON__` (the example asks for Python 3.12 or later), `__PORTFOLIO__`, `__REPO__` and
`__STATE__` placeholders. No Linux example is
shipped: a systemd timer or a cron entry that runs the same command from `server/` does the same
job.

## Hub-side note

The collector state format changed after the collector's first version. On the hub, delete the
old collector `cursors.json` and every `*.jsonl` file from the collector state directory before
the first run of the new collector; the new collector reads each outbox again from the start and
writes its own files.
