"""Unit tests for Forge job I (no model): cascades, reply reading, the scoring and the sign test."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.cause import cascades as C  # noqa: E402
from forge.cause import judge as J  # noqa: E402
from forge.cause import prompts as P  # noqa: E402


class CascadeTests(unittest.TestCase):
    def test_load(self):
        cs = C.load()
        self.assertEqual(len(cs), 12)
        for c in cs:
            self.assertTrue(0 <= c["cause"] < len(c["lines"]))
        self.assertEqual(C.load()[0]["lines"], cs[0]["lines"])  # shuffle is stable

    def test_layer_pick(self):
        c = {"lines": [{"source": "docker"}, {"source": "kmsg"}, {"source": "journal"}], "cause": 1}
        self.assertEqual(C.layer_pick(c), 1)


class ParseTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(P.parse('{"cause": 3}', 5), 2)
        self.assertEqual(P.parse('ok {"cause": 1} done', 5), 0)

    def test_parse_rejects(self):
        self.assertIsNone(P.parse('{"cause": 9}', 5))
        self.assertIsNone(P.parse('{"cause": "3"}', 5))
        self.assertIsNone(P.parse("three", 5))
        self.assertIsNone(P.parse('{"cause": true}', 5))


class JudgeTests(unittest.TestCase):
    def test_sign_test(self):
        self.assertEqual(J.sign_test(0, 0), 1.0)
        self.assertAlmostEqual(J.sign_test(5, 0), 0.0625)
        self.assertEqual(J.sign_test(3, 3), 1.0)

    def test_score(self):
        cs = C.load()
        rows = []
        for c in cs:
            for k in range(3):
                rows.append({"cascade": c["id"], "ask": k, "model": "m", "raw": '{"cause": %d}' % (c["cause"] + 1)})
        rows.append({"cascade": cs[0]["id"], "ask": 9, "model": "m", "raw": "garbage"})
        m = J.score(cs, rows)["m"]
        self.assertEqual(m["right"], 36)
        self.assertEqual(m["valid"], 36)
        self.assertEqual(m["vote_right"], 12)
        self.assertEqual(len(m["only_model"]) + m["heuristic_right"], 12)
        md = J.board_md({"run_id": "1", "cascades": 12, "chance": 0.2, "heuristic_right_all": 6, "models": {"m": m}})
        self.assertIn("| m |", md)

    def test_majority_vote(self):
        cs = C.load()
        c = cs[0]
        wrong = (c["cause"] + 1) % len(c["lines"])
        rows = [{"cascade": c["id"], "ask": 0, "model": "m", "raw": '{"cause": %d}' % (c["cause"] + 1)},
                {"cascade": c["id"], "ask": 1, "model": "m", "raw": '{"cause": %d}' % (c["cause"] + 1)},
                {"cascade": c["id"], "ask": 2, "model": "m", "raw": '{"cause": %d}' % (wrong + 1)}]
        self.assertEqual(J.score(cs, rows)["m"]["vote_right"], 1)


if __name__ == "__main__":
    unittest.main()
