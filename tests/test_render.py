"""P1.5 section B: deploy/render.py. Golden files for both outputs, then one refusal test per check.

Codenames and documentation addresses only (example.invalid, 192.0.2.x, 198.51.100.x, 2001:db8::).
Red until deploy/render.py is implemented.
"""
import importlib.util
import ipaddress
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import api

REPO = H.ROOT
FIXTURES = REPO / "tests" / "fixtures" / "deploy"
SERVICE = "crewkit-status-api.service"
TRAEFIK = "traefik/crewkit-status.yml"
HOME_PATH = re.compile(r"/(Users|home)/")
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]

_spec = importlib.util.spec_from_file_location("ck_render", REPO / "deploy" / "render.py")
render = importlib.util.module_from_spec(_spec)
sys.modules["ck_render"] = render
_spec.loader.exec_module(render)

TLS = dict(install_root="/srv/ckapp", state_dir="/var/lib/ckapp", config_path="/srv/ckapp/status.toml",
           bind_host="192.0.2.10", port=8731, hostname="status.example.invalid",
           entrypoint="web-internal", allow_cidrs=["198.51.100.0/24", "2001:db8::/32"], tls=True,
           cert_resolver="example-resolver")
PLAIN_V6 = dict(install_root="/opt/ckapp-b", state_dir="/var/lib/ckapp-b", config_path="/etc/ckapp-b/status.toml",
                bind_host="2001:db8::10", port=9000, hostname="ck.example.invalid", entrypoint="internal",
                allow_cidrs=["192.0.2.0/24"], tls=False)
REQUIRED = ("install_root", "state_dir", "config_path", "bind_host", "port", "hostname", "entrypoint",
            "allow_cidrs")


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, int):
        return str(value)
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def toml_text(doc) -> str:
    return "".join(f"{key} = {toml_value(value)}\n" for key, value in doc.items())


def golden(name) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class GoldenTests(unittest.TestCase):
    def test_tls_case_matches_both_golden_files(self):
        out = render.render(dict(TLS))
        self.assertEqual(set(out), {SERVICE, TRAEFIK})
        self.assertEqual(out[SERVICE], golden("tls.service"))
        self.assertEqual(out[TRAEFIK], golden("tls.yml"))

    def test_plain_ipv6_case_matches_both_golden_files(self):
        out = render.render(dict(PLAIN_V6))
        self.assertEqual(out[SERVICE], golden("plain-v6.service"))
        self.assertEqual(out[TRAEFIK], golden("plain-v6.yml"))

    def test_the_headers_middleware_uses_the_same_csp_text_as_the_api(self):
        csp = dict(api.SECURITY_HEADERS)["Content-Security-Policy"]
        self.assertIn(csp, render.render(dict(TLS))[TRAEFIK])

    def test_rendering_does_not_change_the_input_and_is_repeatable(self):
        doc = dict(TLS, allow_cidrs=list(TLS["allow_cidrs"]))
        before = dict(doc, allow_cidrs=list(doc["allow_cidrs"]))
        self.assertEqual(render.render(doc), render.render(doc))
        self.assertEqual(doc, before)

    def test_tls_without_a_resolver_gives_an_empty_tls_block(self):
        doc = dict(TLS)
        del doc["cert_resolver"]
        text = render.render(doc)[TRAEFIK]
        self.assertRegex(text, r"(?m)^      tls: \{\}$")
        self.assertNotIn("certResolver", text)


class ShapeTests(unittest.TestCase):
    """Properties that the golden files also pin, stated plainly."""

    def unit(self, doc):
        return render.render(doc)[SERVICE].splitlines()

    def test_the_unit_has_each_required_line_exactly_once(self):
        lines = self.unit(dict(TLS))
        for want in ("ExecStart=/usr/bin/python3 -m ckapp --config /srv/ckapp/status.toml",
                     "WorkingDirectory=/srv/ckapp/current", "Environment=PYTHONPATH=/srv/ckapp/current/server",
                     "Environment=PYTHONDONTWRITEBYTECODE=1", "MemoryMax=64M", "CPUQuota=20%", "Nice=10", "NoNewPrivileges=yes", "PrivateTmp=yes",
                     "ProtectSystem=strict", "ProtectHome=read-only", "ReadWritePaths=/var/lib/ckapp",
                     "Restart=on-failure", "UMask=0077"):
            self.assertEqual(lines.count(want), 1, want)

    def test_the_unit_has_no_user_credentials_or_wildcard_anywhere(self):
        for doc in (TLS, PLAIN_V6):
            text = render.render(dict(doc))[SERVICE]
            for bad in ("User=", "LoadCredential", "0.0.0.0", "::"):
                self.assertNotIn(bad, text, bad)
            self.assertIsNone(re.search(r"(?m)^(Group|DynamicUser|PrivateNetwork)=", text))

    def test_the_router_is_one_host_rule_on_one_entrypoint(self):
        text = render.render(dict(TLS))[TRAEFIK]
        self.assertEqual(text.count("      rule: "), 1)
        self.assertIn("Host(" + chr(96) + "status.example.invalid" + chr(96) + ")", text)
        self.assertEqual(text.count("entryPoints:"), 1)
        self.assertEqual(len(re.findall(r'(?m)^        - "[^"]+"$', text.split("entryPoints:")[1].split("service:")[0])), 1)
        self.assertNotIn("*", text.split("middlewares:")[0])

    def test_the_tls_block_exists_only_when_tls_is_on(self):
        self.assertIn("tls:", render.render(dict(TLS))[TRAEFIK])
        self.assertNotIn("tls", render.render(dict(PLAIN_V6))[TRAEFIK])

    def test_an_ipv6_bind_is_bracketed_in_the_service_url(self):
        self.assertIn('url: "http://[2001:db8::10]:9000"', render.render(dict(PLAIN_V6))[TRAEFIK])
        self.assertIn('url: "http://192.0.2.10:8731"', render.render(dict(TLS))[TRAEFIK])

    def test_every_allowed_range_is_listed_and_no_default_route_is(self):
        text = render.render(dict(TLS))[TRAEFIK]
        for cidr in TLS["allow_cidrs"]:
            self.assertIn('- "' + cidr + '"', text)
        self.assertNotIn("0.0.0.0", text)
        self.assertNotIn("::/0", text)

    def test_validate_accepts_the_boundaries(self):
        for over in (dict(port=1024), dict(port=65535), dict(hostname="a"), dict(hostname="a-b.c1.example.invalid"),
                     dict(allow_cidrs=["192.0.2.5/32"]), dict(entrypoint="a"), dict(entrypoint="web-2"),
                     dict(bind_host="127.0.0.1"), dict(bind_host="::1")):
            render.validate(dict(TLS, **over))
            self.assertEqual(set(render.render(dict(TLS, **over))), {SERVICE, TRAEFIK}, over)


class PrivateNetworkTests(unittest.TestCase):
    def test_private_networks_up_to_slash_8_and_slash_32_are_accepted(self):
        for cidrs in (["10.0.0.0/8"], ["192.168.1.0/24"], ["10.8.0.0/24"], ["172.16.0.0/12"], ["192.168.0.0/16"],
                      ["fd00:abcd::/48"], ["fd00::/32"], ["2001:db8::/32"], ["10.8.0.0/24", "fd00:abcd::/48"],
                      ["100.64.0.0/10"], ["100.101.102.103/32"], ["100.64.0.0/10", "192.168.1.0/24"]):
            doc = dict(TLS, allow_cidrs=cidrs)
            render.validate(doc)
            text = render.render(doc)[TRAEFIK]
            for cidr in cidrs:
                self.assertIn('- "' + cidr + '"', text)


class RefusalTests(unittest.TestCase):
    """Each check refuses on its own, in validate and in render."""

    def refuse(self, label, **over):
        doc = dict(TLS, **over)
        with self.assertRaises(ValueError, msg=("validate", label)):
            render.validate(doc)
        with self.assertRaises(ValueError, msg=("render", label)):
            render.render(doc)

    def test_a_missing_key_or_an_unknown_key(self):
        for key in REQUIRED:
            doc = {k: v for k, v in TLS.items() if k != key}
            with self.assertRaises(ValueError, msg=key):
                render.render(doc)
        with self.assertRaises(ValueError):
            render.render(dict(TLS, extra_key="x"))

    def test_paths_must_be_absolute_plain_and_free_of_injection(self):
        bad = ["", "srv/ckapp", "./ckapp", "/srv/../etc", "/srv/ck app", "/srv/ck\nExecStartPre=/bin/x",
               "/srv/ck\rx", "/srv/%h/x", "/srv/ck;x", "/srv/ck\"x", "/srv/ck\x00x", 5, None, ["/srv/x"]]
        for key in ("install_root", "state_dir", "config_path"):
            for value in bad:
                self.refuse(f"{key}={value!r}", **{key: value})

    def test_bind_host_must_be_a_literal_specific_ip(self):
        for host in ("0.0.0.0", "::", "", "0:0:0:0:0:0:0:0", "::ffff:0.0.0.0", "localhost", "example.invalid",
                     " 192.0.2.10", "192.0.2.10\n", "192.0.2.10:80", "[::1]", 5, None):
            self.refuse(f"bind_host={host!r}", bind_host=host)

    def test_port_is_an_int_from_1024_to_65535(self):
        for port in (0, 1, 80, 1023, 65536, 70000, -1, True, False, "8731", 8731.0, None):
            self.refuse(f"port={port!r}", port=port)

    def test_hostname_is_a_plain_dns_name(self):
        for name in ("", "*.example.invalid", "*", "a b", "x" + chr(96) + ")||Host(" + chr(96) + "y", "-a.example.invalid",
                     "a-.example.invalid", "example..invalid", ".example.invalid", "example.invalid.",
                     "exa_mple.invalid", "host:8080", "a" * 64 + ".example.invalid",
                     ".".join(["a" * 60] * 5), "x.example.invalid\nrule: y", "https://example.invalid", 5, None):
            self.refuse(f"hostname={name!r}", hostname=name)

    def test_entrypoint_is_a_lowercase_name_and_never_a_tunnel(self):
        for name in ("", "Web", "web_internal", "web internal", "web,other", "tunnel", "my-tunnel", "tunnel-2",
                     "web-tunnel-in", 'web"x', "web\nx", ["web"], 5, None):
            self.refuse(f"entrypoint={name!r}", entrypoint=name)

    def test_allow_cidrs_is_a_nonempty_list_of_strict_networks_without_a_default_route(self):
        for cidrs in ([], "198.51.100.0/24", None, 5, [5], [None], [""], ["not-a-cidr"], ["198.51.100.1/24"],
                      ["198.51.100.0/33"], ["198.51.100.0/24\n  - 0.0.0.0/0"], ["0.0.0.0/0"], ["::/0"],
                      ["0.0.0.0/1"], ["0.0.0.0/7"], ["0.0.0.0/8"], ["198.51.100.0/24", "0.0.0.0/0"],
                      ["198.51.100.0/24", "::/0"], ["198.51.100.0/24", "bad"]):
            self.refuse(f"allow_cidrs={cidrs!r}", allow_cidrs=cidrs)

    def test_allow_cidrs_refuses_mapped_public_and_overbroad_networks(self):
        # F1: ::ffff:0:0/96 overlaps all of IPv4 for a Go ipAllowList; public and very wide ranges are refused too.
        for cidr in ("::ffff:0.0.0.0/96", "::ffff:0:0/96", "::ffff:192.0.2.0/120", "::ffff:10.0.0.0/104",
                     "::ffff:8.8.8.0/120", "8.8.8.0/24", "1.1.1.1/32", "2000::/3", "2606:4700::/32",
                     "128.0.0.0/1", "10.0.0.0/7", "8.0.0.0/5", "100.0.0.0/10", "100.128.0.0/9", "fc00::/7", "fe80::/10",
                     "fd00::/16", "fd00::/31"):
            self.refuse(f"allow_cidrs={cidr!r}", allow_cidrs=[cidr])
            self.refuse(f"allow_cidrs=[ok, {cidr!r}]", allow_cidrs=["198.51.100.0/24", cidr])

    def test_tls_must_be_a_bool_and_the_resolver_a_plain_name_only_when_tls(self):
        for tls in ("yes", 1, 0, None, "true"):
            self.refuse(f"tls={tls!r}", tls=tls)
        for resolver in ("", 5, ["x"], "a b", "x\ny", "res" + chr(96), 'a"b', "a" * 200):
            self.refuse(f"cert_resolver={resolver!r}", cert_resolver=resolver)
        self.refuse("resolver without tls", tls=False, cert_resolver="example-resolver")

    def test_nothing_is_produced_for_a_refused_doc(self):
        with self.assertRaises(ValueError):
            render.render(dict(TLS, port=80))


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"

    def run_cli(self, doc, *extra):
        cfg = self.root / "deploy.toml"
        cfg.write_text(toml_text(doc), encoding="utf-8")
        return subprocess.run([sys.executable, str(REPO / "deploy" / "render.py"), "--config", str(cfg),
                               "--out", str(self.out), *extra], capture_output=True, text=True, timeout=30,
                              cwd=self.root)

    def test_it_writes_both_files_and_the_text_equals_the_golden_files(self):
        res = self.run_cli(TLS)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.out / SERVICE).read_text(encoding="utf-8"), golden("tls.service"))
        self.assertEqual((self.out / TRAEFIK).read_text(encoding="utf-8"), golden("tls.yml"))

    def test_load_reads_a_toml_file_into_the_same_settings(self):
        cfg = self.root / "deploy.toml"
        cfg.write_text(toml_text(PLAIN_V6), encoding="utf-8")
        self.assertEqual(render.render(render.load(str(cfg))), render.render(dict(PLAIN_V6)))

    def test_a_refusal_exits_2_with_one_line_writes_nothing_and_echoes_no_value(self):
        res = self.run_cli(dict(TLS, hostname="bad_SENTINEL-VALUE.example.invalid"))
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        self.assertNotIn("SENTINEL", res.stderr + res.stdout)
        self.assertNotIn("Traceback", res.stderr)
        self.assertFalse(self.out.exists() and any(self.out.rglob("*")))

    def test_a_missing_config_file_exits_2(self):
        res = subprocess.run([sys.executable, str(REPO / "deploy" / "render.py"), "--config",
                              str(self.root / "absent.toml"), "--out", str(self.out)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertNotIn("Traceback", res.stderr)


SERVER_TAIL = '\n[clients]\nev = "open"\n\n[intervals]\noutbox = 900\n'


def server_text(**over) -> str:
    """A server config (ckapp.config format) that fits the TLS settings; keys in over replace or add."""
    doc = dict(bind_host="192.0.2.10", port=8731, db_path="/var/lib/ckapp/status.sqlite",
               tokens_path="/var/lib/ckapp/tokens.json", enrol_path="/var/lib/ckapp/enrol.json",
               web_dir="/srv/ckapp/current/web", tls=True)
    doc.update(over)
    return toml_text(doc) + SERVER_TAIL


class ServerConfigTests(unittest.TestCase):
    """F4. Assumed API: render.render(doc, server_config=PATH) (keyword, default None) and the CLI flag
    --server-config PATH. Both load the server config with ckapp.config.load and raise ValueError (CLI:
    exit 2, one line, no value echoed) when db_path, tokens_path or enrol_path is not an absolute path
    under state_dir, when web_dir is not <install_root>/current/web, or when bind_host or port differ
    from the deploy settings."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"

    def server(self, text) -> str:
        path = self.root / "status.toml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def refuse(self, label, doc=None, **over):
        path = self.server(server_text(**over))
        with self.assertRaises(ValueError, msg=label) as ctx:
            render.render(dict(doc or TLS), server_config=path)
        self.assertNotIn("SENTINEL", str(ctx.exception))

    def run_cli(self, doc, server_path):
        cfg = self.root / "deploy.toml"
        cfg.write_text(toml_text(doc), encoding="utf-8")
        return subprocess.run([sys.executable, str(REPO / "deploy" / "render.py"), "--config", str(cfg),
                               "--out", str(self.out), "--server-config", server_path],
                              capture_output=True, text=True, timeout=30, cwd=self.root)

    def test_a_matching_config_is_accepted_and_the_output_is_unchanged(self):
        path = self.server(server_text())
        self.assertEqual(render.render(dict(TLS), server_config=path), render.render(dict(TLS)))

    def test_the_shipped_fixture_is_accepted(self):
        path = str(FIXTURES / "server-tls.toml")
        self.assertEqual(render.render(dict(TLS), server_config=path), render.render(dict(TLS)))

    def test_a_matching_config_for_the_other_case_is_accepted(self):
        path = self.server(server_text(bind_host="2001:db8::10", port=9000, db_path="/var/lib/ckapp-b/s.sqlite",
                                       tokens_path="/var/lib/ckapp-b/t.json", enrol_path="/var/lib/ckapp-b/e.json",
                                       web_dir="/opt/ckapp-b/current/web"))
        self.assertEqual(set(render.render(dict(PLAIN_V6), server_config=path)), {SERVICE, TRAEFIK})

    def test_a_state_path_that_is_relative_is_refused(self):
        for key in ("db_path", "tokens_path", "enrol_path"):
            for value in ("data/x", "x", "./x", "", "SENTINEL/x"):
                self.refuse(f"{key}={value!r}", **{key: value})

    def test_a_state_path_outside_state_dir_is_refused(self):
        for key in ("db_path", "tokens_path", "enrol_path"):
            for value in ("/var/lib/other/x", "/var/lib/ckapp2/x", "/var/lib/ckapp/../ckapp2/x", "/var/lib/x",
                          "/srv/ckapp/x", "/tmp/SENTINEL/x", "/var/lib/ckapp/../../etc/x", "/"):
                self.refuse(f"{key}={value!r}", **{key: value})

    def test_a_web_dir_that_is_not_the_current_web_is_refused(self):
        for value in ("web", "/srv/ckapp/web", "/srv/ckapp/current", "/srv/ckapp/current/web2", "/srv/other/current/web",
                      "/srv/ckapp/releases/x/web", "/srv/ckapp/current/../current/web", "/var/lib/ckapp/web", ""):
            self.refuse(f"web_dir={value!r}", web_dir=value)

    def test_a_missing_web_dir_is_refused(self):
        text = server_text().replace('web_dir = "/srv/ckapp/current/web"\n', "")
        self.assertNotIn("web_dir", text)
        with self.assertRaises(ValueError):
            render.render(dict(TLS), server_config=self.server(text))

    def test_a_bind_host_or_port_that_differs_is_refused(self):
        self.refuse("host", bind_host="192.0.2.11")
        self.refuse("host v6", bind_host="::1")
        self.refuse("host loopback", bind_host="127.0.0.1")
        self.refuse("port", port=8732)
        self.refuse("port other", port=8787)
        self.refuse("both", bind_host="192.0.2.11", port=8732)

    def test_an_unreadable_or_invalid_server_config_is_refused(self):
        for label, text in (("not toml", "this is = = not toml\n"), ("no keys", ""),
                            ("bad host", server_text(bind_host="0.0.0.0"))):
            with self.assertRaises((ValueError, OSError), msg=label):
                render.render(dict(TLS), server_config=self.server(text))
        with self.assertRaises((ValueError, OSError)):
            render.render(dict(TLS), server_config=str(self.root / "absent.toml"))

    def test_the_cli_accepts_a_matching_config_and_writes_the_golden_files(self):
        res = self.run_cli(TLS, str(FIXTURES / "server-tls.toml"))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.out / SERVICE).read_text(encoding="utf-8"), golden("tls.service"))
        self.assertEqual((self.out / TRAEFIK).read_text(encoding="utf-8"), golden("tls.yml"))

    def test_the_cli_refuses_a_mismatch_with_one_line_and_writes_nothing(self):
        for label, text in (("relative", server_text(db_path="data/SENTINEL.sqlite")),
                            ("outside", server_text(tokens_path="/var/lib/SENTINEL/t.json")),
                            ("web", server_text(web_dir="/srv/SENTINEL/web")),
                            ("host", server_text(bind_host="192.0.2.99")), ("port", server_text(port=9999))):
            res = self.run_cli(TLS, self.server(text))
            self.assertEqual(res.returncode, 2, (label, res.stderr))
            self.assertEqual(len(res.stderr.strip().splitlines()), 1, (label, res.stderr))
            self.assertNotIn("Traceback", res.stderr)
            self.assertFalse(res.stderr.startswith("usage:"), (label, res.stderr))
            self.assertNotIn("SENTINEL", res.stderr + res.stdout)
            self.assertFalse(self.out.exists() and any(self.out.rglob("*")), label)

    def test_the_cli_refuses_a_missing_or_broken_server_config_without_a_traceback(self):
        for path in (str(self.root / "absent.toml"), self.server("= = broken\n")):
            res = self.run_cli(TLS, path)
            self.assertEqual(res.returncode, 2, res.stderr)
            self.assertNotIn("Traceback", res.stderr)
            self.assertFalse(res.stderr.startswith("usage:"), res.stderr)
            self.assertFalse(self.out.exists() and any(self.out.rglob("*")))


class ShippedFilesTests(unittest.TestCase):
    def test_the_example_toml_loads_and_uses_only_placeholder_values(self):
        doc = render.load(str(REPO / "deploy" / "deploy.example.toml"))
        self.assertTrue(doc["hostname"].endswith(".invalid"))
        self.assertTrue(any(ipaddress.ip_address(doc["bind_host"]) in net for net in DOC_NETS))
        for cidr in doc["allow_cidrs"]:
            self.assertTrue(any(ipaddress.ip_network(cidr).subnet_of(net) for net in DOC_NETS if net.version == ipaddress.ip_network(cidr).version), cidr)
        self.assertTrue(set(render.render(doc)) == {SERVICE, TRAEFIK})

    def test_no_shipped_deploy_file_or_golden_names_a_home_path(self):
        paths = [p for p in (REPO / "deploy").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        paths += [p for p in FIXTURES.rglob("*") if p.is_file()]
        self.assertTrue(paths)
        for path in paths:
            self.assertIsNone(HOME_PATH.search(path.read_text(encoding="utf-8")), str(path.relative_to(REPO)))


if __name__ == "__main__":
    unittest.main()
