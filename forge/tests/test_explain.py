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
GOOD = ("CAUSE: The media drive disconnected from USB.\nDEVICE: The USB media drive on the TV box.\n"
        "APPS: Jellyfin, Sonarr\nADVICE: Check the USB cable and power for the drive.")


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


class ParseTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(P.parse(GOOD)["apps"], "Jellyfin, Sonarr")
        self.assertIsNone(P.parse(GOOD + "\nExtra"))
        self.assertIsNone(P.parse("nope"))


class CheckTests(unittest.TestCase):
    inc = INCS["usb-media-drop"]

    def test_pass(self):
        self.assertTrue(J.check(self.inc, GOOD)["pass"])

    def test_missing_app(self):
        r = J.check(self.inc, GOOD.replace("Jellyfin, Sonarr", "Jellyfin"))
        self.assertFalse(r["pass"])
        self.assertFalse(r["apps"])

    def test_wrong_cause(self):
        r = J.check(self.inc, GOOD.replace("The media drive disconnected from USB.", "The network was slow."))
        self.assertFalse(r["cause"])

    def test_invented_fact(self):
        r = J.check(self.inc, GOOD.replace("Check the USB cable", "Check frigate and the USB cable"))
        self.assertEqual(r["invented"], ["frigate"])
        self.assertFalse(r["pass"])

    def test_bad_format(self):
        self.assertFalse(J.check(self.inc, "just some text")["format"])

    def test_word_boundaries(self):
        self.assertTrue(J.has_word("the usb drive", "usb"))
        self.assertFalse(J.has_word("husband", "usb"))


class ScoreTests(unittest.TestCase):
    def test_board(self):
        rows = [{"incident": "usb-media-drop", "ask": 0, "model": "m", "tokens": 50, "seconds": 2.0, "raw": GOOD},
                {"incident": "usb-media-drop", "ask": 1, "model": "m", "tokens": 70, "seconds": 3.0, "raw": "bad"}]
        m = J.score(list(INCS.values()), rows)["m"]
        self.assertEqual((m["n"], m["pass"], m["format"]), (2, 1, 1))
        md = J.board_md({"run_id": "1", "incidents": 8, "models": {"m": m}})
        self.assertIn("passes per 1000 tokens", md)


if __name__ == "__main__":
    unittest.main()
