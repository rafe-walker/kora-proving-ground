"""Unit tests for Forge job J (no model, no Rust): specs, reply reading, scoring, the board."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.rules import judge as J  # noqa: E402
from forge.rules import prompts as P  # noqa: E402
from forge.rules import specs as S  # noqa: E402


class SpecTests(unittest.TestCase):
    def test_specs_load(self):
        s = S.load()
        self.assertEqual(sum(1 for x in s.values() if x["kind"] == "parser"), 3)
        self.assertEqual(sum(1 for x in s.values() if x["kind"] == "scrub"), 3)
        for sp in s.values():
            self.assertGreaterEqual(len(sp["examples"]), 3)
            if sp["kind"] == "parser":
                for e in sp["examples"]:
                    self.assertEqual(set(e["expect"]), set(sp["groups"]))
                    self.assertTrue(sp["negatives"])
            else:
                for e in sp["examples"]:
                    self.assertIn(e["secret"], e["line"])

    def test_benign_corpus(self):
        self.assertGreater(len(S.benign_corpus()), 40)

    def test_prompts(self):
        s = S.load()
        for sp in s.values():
            m = P.messages(sp)
            self.assertIn(sp["examples"][0]["line"], m[1]["content"])


class ExtractTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(P.extract('x {"pattern": "a+", "replacement": "b"} y'), ("a+", "b"))

    def test_default_replacement(self):
        self.assertEqual(P.extract('{"pattern": "a+"}'), ("a+", "<redacted>"))

    def test_junk(self):
        self.assertEqual(P.extract("no json"), (None, None))
        self.assertEqual(P.extract('{"pattern": 3}'), (None, None))
        self.assertEqual(P.extract('{"pattern": "' + "a" * 2001 + '"}'), (None, None))


PARSER = {"kind": "parser", "groups": ["a"], "negatives": [], "examples": []}
SCRUB = {"kind": "scrub", "examples": [], "benign": []}


class ScoreTests(unittest.TestCase):
    def good(self, **kw):
        r = {"compiled": True, "examples": [{"ok": True}], "negatives_matched": 0, "benign_changed": 0,
             "fuzz": {"ok": True, "worst_ms": 3}}
        r.update(kw)
        return r

    def test_accept(self):
        self.assertTrue(J.score(PARSER, self.good())["ok"])
        self.assertTrue(J.score(SCRUB, self.good())["ok"])

    def test_compile(self):
        self.assertEqual(J.score(PARSER, {"compiled": False, "error": "x"})["stage"], "compile")

    def test_examples(self):
        r = self.good(examples=[{"ok": True}, {"ok": False, "why": "group a: got x"}])
        self.assertEqual(J.score(PARSER, r)["stage"], "examples")

    def test_negatives_only_for_parsers(self):
        self.assertEqual(J.score(PARSER, self.good(negatives_matched=2))["stage"], "negatives")
        self.assertTrue(J.score(SCRUB, self.good(negatives_matched=2))["ok"])

    def test_benign_only_for_rules(self):
        self.assertEqual(J.score(SCRUB, self.good(benign_changed=1))["stage"], "benign")

    def test_fuzz(self):
        self.assertEqual(J.score(PARSER, self.good(fuzz={"ok": False, "worst_ms": 900}))["stage"], "fuzz")

    def test_board(self):
        b = {"run_id": "1", "flynnos_commit": "a" * 40, "benign_lines": 64,
             "specs": {"s": {"kind": "scrub", "about": "x"}},
             "results": [{"spec": "s", "model": "m", "ok": False, "stage": "benign", "why": "it changes 2 clean lines"}],
             "accepted": {}}
        self.assertIn("0 of 1 specs", J.board_md(b))


if __name__ == "__main__":
    unittest.main()
