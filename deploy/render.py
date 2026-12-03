#!/usr/bin/env python3
"""Render the systemd --user unit and the Traefik file-provider config from one deploy toml.

  load(path) -> dict          read a deploy toml and validate it (ValueError on any refusal)
  validate(doc) -> dict       check every value, return the normalised settings (ValueError)
  render(doc, server_config=None) -> dict
                              {"crewkit-status-api.service": text, "traefik/crewkit-status.yml": text};
                              validates first, so nothing is produced for a refused doc; with a
                              server config path it also checks that file fits the deploy settings
  main(argv) -> int           --config FILE --out DIR [--server-config FILE]; 0 on success, 2 with a
                              one-line error on refusal

The text comes from deploy/templates. Every value is checked before any text is made, and an error
message never repeats a value. Stdlib only, apart from the server package for the bind check and
the security-header text, so the proxy and the API cannot drift apart.
"""
from __future__ import annotations

import ipaddress
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "server"))

from ckapp import api, config  # noqa: E402

SERVICE_NAME = "crewkit-status-api.service"
TRAEFIK_NAME = "traefik/crewkit-status.yml"
TEMPLATES = HERE / "templates"

REQUIRED = ("install_root", "state_dir", "config_path", "bind_host", "port", "hostname", "entrypoint",
            "allow_cidrs")
OPTIONAL = ("tls", "cert_resolver")
PATH = re.compile(r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOSTNAME = re.compile(rf"{LABEL}(?:\.{LABEL})*")
ENTRYPOINT = re.compile(r"[a-z0-9][a-z0-9-]*")
RESOLVER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
TOKEN = re.compile(r"@@([A-Z_]+)@@")
NO_DEFAULT_ROUTE = (ipaddress.ip_network("0.0.0.0/8"), ipaddress.ip_network("::/8"))
SHARED_CGNAT = ipaddress.ip_network("100.64.0.0/10")
MAPPED = ipaddress.ip_network("::ffff:0:0/96")
MIN_PREFIX = {4: 8, 6: 32}


def _refuse(key: str, why: str) -> ValueError:
    return ValueError(f"deploy: {key} {why}")


def _path(doc: dict, key: str) -> str:
    value = doc[key]
    if (not isinstance(value, str) or len(value) > 200 or PATH.fullmatch(value) is None
            or any(part in (".", "..") for part in value.split("/"))):
        raise _refuse(key, "must be a plain absolute path")
    return value


def _bind_host(value) -> str:
    if not isinstance(value, str) or "%" in value:
        raise _refuse("bind_host", "must be a literal IP address")
    try:
        config.check_bind(value)
    except ValueError:
        raise _refuse("bind_host", "must be a specific literal IP address") from None
    return str(ipaddress.ip_address(value))


def _port(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1024 <= value <= 65535:
        raise _refuse("port", "must be an integer from 1024 to 65535")
    return value


def _hostname(value) -> str:
    if (not isinstance(value, str) or len(value) > 253 or HOSTNAME.fullmatch(value) is None):
        raise _refuse("hostname", "must be a plain DNS name")
    return value


def _entrypoint(value) -> str:
    if (not isinstance(value, str) or len(value) > 63 or ENTRYPOINT.fullmatch(value) is None
            or "tunnel" in value):
        raise _refuse("entrypoint", "must be a lowercase name and not a tunnel")
    return value


def _cidrs(value) -> list:
    if not isinstance(value, list) or not value or len(value) > 256:
        raise _refuse("allow_cidrs", "must be a non-empty list of networks")
    nets = []
    for item in value:
        if not isinstance(item, str) or "/" not in item:
            raise _refuse("allow_cidrs", "must hold only networks written as address/length")
        try:
            net = ipaddress.ip_network(item, strict=True)
        except ValueError:
            raise _refuse("allow_cidrs", "must hold only valid networks") from None
        if any(net.version == bad.version and net.supernet_of(bad) for bad in NO_DEFAULT_ROUTE):
            raise _refuse("allow_cidrs", "must not hold a default route")
        if net.version == 6 and net.overlaps(MAPPED):
            raise _refuse("allow_cidrs", "must not overlap the IPv4-mapped range")
        if not (net.is_private or (net.version == 4 and net.subnet_of(SHARED_CGNAT))):
            raise _refuse("allow_cidrs", "must hold only private networks")
        if net.prefixlen < MIN_PREFIX[net.version]:
            raise _refuse("allow_cidrs", "must not hold a network that broad")
        nets.append(str(net))
    return nets


def validate(doc: dict) -> dict:
    """Check every value; return the normalised settings, or raise ValueError (no value echoed)."""
    if not isinstance(doc, dict):
        raise ValueError("deploy: the settings must be a table")
    for key in REQUIRED:
        if key not in doc:
            raise _refuse(key, "is missing")
    if set(doc) - set(REQUIRED) - set(OPTIONAL):
        raise ValueError("deploy: an unknown key")
    out = {key: _path(doc, key) for key in ("install_root", "state_dir", "config_path")}
    out["bind_host"] = _bind_host(doc["bind_host"])
    out["port"] = _port(doc["port"])
    out["hostname"] = _hostname(doc["hostname"])
    out["entrypoint"] = _entrypoint(doc["entrypoint"])
    out["allow_cidrs"] = _cidrs(doc["allow_cidrs"])
    tls = doc.get("tls", False)
    if not isinstance(tls, bool):
        raise _refuse("tls", "must be true or false")
    out["tls"] = tls
    if "cert_resolver" in doc:
        resolver = doc["cert_resolver"]
        if not tls or not isinstance(resolver, str) or RESOLVER.fullmatch(resolver) is None:
            raise _refuse("cert_resolver", "must be a plain name and only with tls")
        out["cert_resolver"] = resolver
    return out


def load(path: str) -> dict:
    """Read a deploy toml and validate it. OSError for a file that cannot be read."""
    with open(path, "rb") as handle:
        try:
            doc = tomllib.load(handle)
        except (tomllib.TOMLDecodeError, UnicodeError):
            raise ValueError("deploy: the file is not valid TOML") from None
    return validate(doc)


def _fill(template: str, values: dict, blocks: dict) -> str:
    """Replace @@NAME@@ words; a line holding only a block word becomes the block's lines."""
    out = []
    for line in template.splitlines(keepends=True):
        word = line.strip()
        if word in blocks:
            indent = line[:len(line) - len(line.lstrip())]
            out.extend(indent + text + "\n" for text in blocks[word])
        else:
            out.append(TOKEN.sub(lambda match: values[match.group(1)], line))
    return "".join(out)


def _template(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8")


def _state_path(value, state_dir: str) -> bool:
    """True for an absolute path with no dot parts that lies strictly under state_dir."""
    return (isinstance(value, str) and value.startswith("/")
            and not any(part in (".", "..", "") for part in value[1:].split("/"))
            and value.startswith(state_dir + "/"))


def _same_host(left: str, right: str) -> bool:
    try:
        return ipaddress.ip_address(left) == ipaddress.ip_address(right)
    except ValueError:
        return False


def check_server_config(cfg: dict, path: str) -> None:
    """Refuse (ValueError, no value echoed) a server config that does not fit the validated settings.

    db_path, tokens_path and enrol_path (when set) must be absolute and under state_dir, web_dir must
    be <install_root>/current/web, and bind_host and port must equal the deploy settings. OSError
    for a file that cannot be read.
    """
    try:
        server = config.load(path)
    except (tomllib.TOMLDecodeError, UnicodeError):
        raise ValueError("deploy: the server config is not valid TOML") from None
    except ValueError:
        raise ValueError("deploy: the server config is not valid") from None
    for key, value in (("db_path", server.db_path), ("tokens_path", server.tokens_path),
                       ("enrol_path", server.enrol_path)):
        if key == "enrol_path" and value is None:
            continue
        if not _state_path(value, cfg["state_dir"]):
            raise _refuse(f"server config {key}", "must be an absolute path under state_dir")
    if server.web_dir != cfg["install_root"] + "/current/web":
        raise _refuse("server config web_dir", "must be <install_root>/current/web")
    if not _same_host(server.bind_host, cfg["bind_host"]):
        raise _refuse("server config bind_host", "must equal the deploy bind_host")
    if server.bind_port != cfg["port"]:
        raise _refuse("server config port", "must equal the deploy port")


def render(doc: dict, server_config: str | None = None) -> dict:
    """The two files, as text. Raises ValueError, and makes nothing, for a refused doc.

    With server_config (a path), that server config must fit the deploy settings; see
    check_server_config.
    """
    cfg = validate(doc)
    if server_config is not None:
        check_server_config(cfg, server_config)
    csp = dict(api.SECURITY_HEADERS)["Content-Security-Policy"]
    if '"' in csp or "\\" in csp:
        raise ValueError("deploy: the security policy text cannot be quoted")
    host = cfg["bind_host"]
    host = f"[{host}]" if ipaddress.ip_address(host).version == 6 else host
    if not cfg["tls"]:
        tls_block = []
    elif "cert_resolver" in cfg:
        tls_block = ["tls:", f'  certResolver: "{cfg["cert_resolver"]}"']
    else:
        tls_block = ["tls: {}"]
    service = _fill(_template("crewkit-status-api.service.tmpl"), {
        "INSTALL_ROOT": cfg["install_root"], "CONFIG_PATH": cfg["config_path"],
        "STATE_DIR": cfg["state_dir"]}, {})
    traefik = _fill(_template("crewkit-status.yml.tmpl"), {
        "HOSTNAME": cfg["hostname"], "ENTRYPOINT": cfg["entrypoint"], "CSP": csp,
        "URL": f"http://{host}:{cfg['port']}"}, {
        "@@TLS_BLOCK@@": tls_block, "@@ALLOW_CIDRS@@": [f'- "{cidr}"' for cidr in cfg["allow_cidrs"]]})
    return {SERVICE_NAME: service, TRAEFIK_NAME: traefik}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    pairs = list(zip(args[::2], args[1::2]))
    flags = [flag for flag, _ in pairs]
    if (len(args) % 2 or len(set(flags)) != len(flags) or not {"--config", "--out"} <= set(flags)
            or set(flags) - {"--config", "--out", "--server-config"}):
        print("usage: render.py --config FILE --out DIR [--server-config FILE]", file=sys.stderr)
        return 2
    opts = dict(pairs)
    try:
        files = render(load(opts["--config"]), server_config=opts.get("--server-config"))
        out = Path(opts["--out"])
        for name, text in files.items():
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    except ValueError as err:
        print(str(err) if str(err).startswith("deploy: ") else "deploy: refused", file=sys.stderr)
        return 2
    except OSError:
        print("deploy: cannot read a config file or write the output", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
