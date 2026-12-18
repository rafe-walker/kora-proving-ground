"""Unit tests for Forge job L (no model, no network): windows, reading replies, the literal-line judge."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.mine import fetch as F  # noqa: E402
from forge.mine import judge as J  # noqa: E402
from forge.mine import prompts as P  # noqa: E402
from forge.mine import windows as W  # noqa: E402

CODE = '\n'.join([
    'static void a(void)',
    '{',
    '\tdev_err(&udev->dev, "USB disconnect, device number %d\\n", n);',
    '\tpr_info("hub reset failed with status %d", rc);',
    '}',
    'int x = 3;',
])


class FetchTests(unittest.TestCase):
    def test_blob_id_is_gits(self):
        self.assertEqual(F.blob_id(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")

    def test_pins_are_well_formed(self):
        import re
        for s in F.load():
            self.assertRegex(s["commit"], r"^[0-9a-f]{40}$")
            self.assertRegex(s["blob"], r"^[0-9a-f]{40}$")
            self.assertNotIn("..", s["path"])
            self.assertTrue(re.fullmatch(r"[\w.-]+/[\w.-]+", s["repo"]))


class WindowTests(unittest.TestCase):
    def test_windows(self):
        w = W.windows(CODE, size=6)
        self.assertEqual(len(w), 1)
        self.assertEqual((w[0]["start"], w[0]["end"], w[0]["hits"]), (1, 6, 2))

    def test_pick_spreads(self):
        ws = [{"start": i} for i in range(10)]
        self.assertEqual([w["start"] for w in W.pick(ws, 3)], [0, 3, 6])
        self.assertEqual(W.pick(ws, 0), [])

    def test_numbered(self):
        self.assertTrue(W.numbered(CODE, 3, 3).startswith("3| "))


class ParseTests(unittest.TestCase):
    def test_parse(self):
        got = P.parse('x [{"line": 3, "format": "USB disconnect, device number %d"}, {"line": "4", "format": "bad"}]')
        self.assertEqual(got, [{"line": 3, "format": "USB disconnect, device number %d"}])
        self.assertEqual(P.parse("nothing"), [])


class JudgeTests(unittest.TestCase):
    lines = CODE.splitlines()
    win = {"start": 1, "end": 6, "source": "s"}

    def run_one(self, line, fmt, seen=None):
        return J.judge_one({"line": line, "format": fmt}, self.lines, self.win, seen or set(), CODE)

    def test_kept(self):
        self.assertEqual(self.run_one(3, "USB disconnect, device number %d"), (True, "kept"))

    def test_wrong_line(self):
        self.assertEqual(self.run_one(4, "USB disconnect, device number %d"), (False, "wrong line"))

    def test_invented(self):
        self.assertEqual(self.run_one(3, "The widget exploded loudly"), (False, "invented"))

    def test_outside_window(self):
        self.assertEqual(self.run_one(40, "USB disconnect, device number %d"), (False, "outside the window"))

    def test_not_in_a_string(self):
        lines = ["usb_disconnect_device number is here"]
        self.assertEqual(J.judge_one({"line": 1, "format": "disconnect_device number is"}, lines,
                                     {"start": 1, "end": 1}, set(), lines[0]), (False, "not inside a quoted string"))

    def test_short(self):
        self.assertEqual(self.run_one(3, "USB"), (False, "too short or no words"))

    def test_duplicate(self):
        self.assertEqual(self.run_one(3, "USB disconnect, device number %d", {("s", "USB disconnect, device number %d")}),
                         (False, "duplicate"))

    def test_template(self):
        self.assertEqual(J.template("device number %d on port %s: {0}"), "device number * on port *: *")
        self.assertEqual(J.template("rate %5.2f%% of %lu"), "rate *% of *")


if __name__ == "__main__":
    unittest.main()
