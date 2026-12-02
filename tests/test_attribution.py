import inspect
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import attribution, envelope
from ckapp.attribution import attribute

LM, WL = H.LANE_MAP, H.WALLED


def line(**kw):
    fields = dict(to="owner", scope="mac", needs="owner", due="2026-12-01T10:00Z", body="b")
    fields.update(kw)
    return H.mkline("x-1", 1, "ask", **fields)


class AttributionTests(unittest.TestCase):
    def test_relay_line_naming_walled_lane_is_walled_client(self):
        ln = line(scope="ca-lane-1", by="ca-lane-1", via="hub-1", body="CANARY-client-a-1 x")
        self.assertEqual(attribute(ln, LM, WL), "client-a")

    def test_walled_scope_with_ev_by_is_walled(self):
        ln = line(scope="cb-lane-1", by="ev-lane-1", via="hub-1")
        self.assertEqual(attribute(ln, LM, WL), "client-b")

    def test_walled_beats_ev_in_every_position(self):
        for field in ("scope", "to", "by", "via"):
            kw = {"scope": "ev-lane-1", "to": "ev-lane-2", "by": "ev-lane-1", "via": "ev-lane-2"}
            kw[field] = "ca-lane-1"
            self.assertEqual(attribute(line(**kw), LM, WL), "client-a", field)

    def test_to_token_names_walled_lane(self):
        self.assertEqual(attribute(line(to="ca-lane-1", by="hub-1"), LM, WL), "client-a")

    def test_via_token_names_walled_lane(self):
        self.assertEqual(attribute(line(by="ev-lane-1", via="cb-lane-1"), LM, WL), "client-b")

    def test_ev_lane_is_ev(self):
        self.assertEqual(attribute(line(by="ev-lane-1"), LM, WL), "ev")
        self.assertEqual(attribute(line(to="ev-lane-2", by="owner"), LM, WL), "ev")

    def test_no_lane_token_is_unattributed(self):
        self.assertEqual(attribute(line(by="hub-1"), LM, WL), "unattributed")
        self.assertEqual(attribute(line(by="owner", via="hub-1"), LM, WL), "unattributed")
        self.assertEqual(attribute(line(), {}, frozenset()), "unattributed")

    def test_body_is_never_consulted(self):
        ln = line(by="ev-lane-1", body="ca-lane-1 cb-lane-1 CANARY-client-a-9")
        self.assertEqual(attribute(ln, LM, WL), "ev")
        ln = line(by="hub-1", body="scope=ca-lane-1 by=ca-lane-1")
        self.assertEqual(attribute(ln, LM, WL), "unattributed")

    def test_two_walled_clients_pick_smallest(self):
        ln = line(scope="cb-lane-1", by="ca-lane-1")
        self.assertEqual(attribute(ln, LM, WL), "client-a")

    def test_lane_map_decides_not_names(self):
        ln = line(by="ev-lane-1")
        self.assertEqual(attribute(ln, {"ev-lane-1": "other"}, WL), "other")

    def test_file_path_is_never_an_input(self):
        params = list(inspect.signature(attribution.attribute).parameters)
        self.assertEqual(params, ["line", "lane_map", "walled"])
        ln = line(scope="ca-lane-1", by="ca-lane-1", via="hub-1")
        self.assertEqual(attribute(ln, LM, WL), attribute(ln, LM, WL))

    def test_same_line_in_two_files_same_answer(self):
        text = H.raw_lines("hub-relay.md")[0]
        a = envelope.parse(text)
        b = envelope.parse(text)
        self.assertIsNot(a, None)
        self.assertEqual(attribute(a, LM, WL), attribute(b, LM, WL))
        self.assertEqual(attribute(a, LM, WL), "client-a")

    def test_fixture_hub_relay_expected_clients(self):
        got = {ln.id: attribute(ln, LM, WL) for _, ln in H.load_lines("hub-relay.md")}
        self.assertEqual(got, {
            "hx-1": "client-a", "hx-2": "client-b", "hx-3": "client-a", "hx-4": "unattributed",
            "hx-5": "client-b", "hx-6": "client-b", "hx-7": "client-a",
        })

    def test_fixture_ev_lines_never_walled(self):
        for _, ln in H.load_lines("ev.md"):
            self.assertNotIn(attribute(ln, LM, WL), WL, ln.id)


if __name__ == "__main__":
    unittest.main()
