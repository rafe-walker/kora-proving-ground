"""Unit tests for Forge job H (lab part): the fact-checklist judge, no model."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.explain import incidents as I  # noqa: E402
from forge.explain import judge as J  # noqa: E402
from forge.explain import prompts as P  # noqa: E402

INCS = {i["id"]: i for i in I.load()}
# What Kora shows for an accepted answer (its own format; names put back).
GOOD = ("What: The tv-box lost its USB media drive. Likely cause: The drive disconnected from USB. "
        "Check: Look at the USB cable and power for the drive.")


class IncidentTests(unittest.TestCase):
    def test_load(self):
        self.assertEqual(len(INCS), 8)
        for i in INCS.values():
            self.assertTrue(i["truth"]["apps"] and i["truth"]["cause_any"] and i["lines"])
            for a in i["truth"]["apps"]:
                self.assertNotIn(a, i["forbidden"])

    def test_forbidden_are_other_incidents_apps(self):
        self.assertIn("frigate", INCS["usb-media-drop"]["forbidden"])
        self.assertNotIn("sonarr", INCS["usb-media-drop"]["forbidden"])
        self.assertNotIn("sonarr", INCS["vpn-container"]["forbidden"])  # a shared app is not forbidden


class RequestTests(unittest.TestCase):
    def test_every_incident_has_kora_context(self):
        for i in INCS.values():
            k = i["kora"]
            self.assertRegex(k["machine_id"], r"^DV-\d+$")
            self.assertTrue(k["failing"] and k["affected"])
            # the failing part is a plain map node name, and its words reach a device word of the truth
            words = " ".join(k["failing"].split("_"))
            self.assertTrue(any(J.has_word(words, w) for w in i["truth"]["device_any"]), i["id"])

    def test_request_shape(self):
        r = P.request("finish", INCS["usb-media-drop"], "raw reply")
        self.assertEqual((r["op"], r["machines"], r["failing"]), ("finish", ["DV-91"], "media_drive"))
        self.assertEqual(r["known"][0]["names"], ["tv-box", "DV-91"])
        self.assertEqual(r["raw"], "raw reply")
        self.assertNotIn("raw", P.request("prompt", INCS["usb-media-drop"]))

    def test_messages_are_what_kora_built(self):
        m = P.messages({"incident": "x", "system": "S", "user": "U"})
        self.assertEqual([x["role"] for x in m], ["system", "user"])
        self.assertEqual((m[0]["content"], m[1]["content"]), ("S", "U"))


class ParseTests(unittest.TestCase):
    def test_parse(self):
        p = P.parts(GOOD)
        self.assertTrue(p["what"].startswith("The tv-box lost") and p["check"].startswith("Look at"))
        self.assertIsNone(P.parts("nope"))
        self.assertIsNone(P.parts(None))


class CheckTests(unittest.TestCase):
    inc = INCS["usb-media-drop"]

    def test_pass(self):
        self.assertTrue(J.check(self.inc, GOOD)["pass"])

    def test_device_must_be_in_what(self):
        # the device word only in CHECK does not count
        r = J.check(self.inc, GOOD.replace("lost its USB media drive", "lost a disk")
                    .replace("Look at the USB cable", "Look at the media drive cable"))
        self.assertFalse(r["device"])
        self.assertFalse(r["pass"])

    def test_wrong_cause(self):
        r = J.check(self.inc, GOOD.replace("USB media drive", "media drive").replace("disconnected from USB", "was slow"))
        self.assertFalse(r["cause"])

    def test_invented_fact(self):
        r = J.check(self.inc, GOOD.replace("Look at the USB cable", "Look at frigate and the USB cable"))
        self.assertEqual(r["invented"], ["frigate"])
        self.assertFalse(r["pass"])

    def test_dropped_by_kora(self):
        r = J.check(self.inc, None)
        self.assertFalse(r["format"])
        self.assertFalse(r["pass"])

    def test_word_boundaries(self):
        self.assertTrue(J.has_word("the usb drive", "usb"))
        self.assertFalse(J.has_word("husband", "usb"))


class ScoreTests(unittest.TestCase):
    def test_board(self):
        rows = [{"incident": "usb-media-drop", "ask": 0, "model": "m", "tokens": 50, "seconds": 2.0, "raw": "x"},
                {"incident": "usb-media-drop", "ask": 1, "model": "m", "tokens": 70, "seconds": 3.0, "raw": "bad"}]
        shown = {("usb-media-drop", 0, "m"): GOOD, ("usb-media-drop", 1, "m"): None}
        m = J.score(list(INCS.values()), rows, shown)["m"]
        self.assertEqual((m["n"], m["pass"], m["format"], m["device"]), (2, 1, 1, 1))
        md = J.board_md({"run_id": "1", "incidents": 8, "models": {"m": m}})
        self.assertIn("passes per 1000 tokens", md)
        self.assertIn("device in WHAT", md)


class PlanTests(unittest.TestCase):
    def test_pin_is_a_full_sha_and_9b_is_a_default(self):
        import json
        pin = json.loads((ROOT / "forge/explain/pins.json").read_text())["flynnos"]
        self.assertRegex(pin["commit"], r"^[0-9a-f]{40}$")
        wf = (ROOT / ".github/workflows/forge-explain-lab.yml").read_text()
        self.assertIn("qwen35-9b", wf)
        self.assertIn('"id": "qwen35-9b"', (ROOT / "forge/models.json").read_text())


if __name__ == "__main__":
    unittest.main()
