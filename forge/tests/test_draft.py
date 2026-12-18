"""Unit tests for Forge job E (no model, no Rust): prompts, scoring, the board."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.draft import corpus as C  # noqa: E402
from forge.draft import judge as J  # noqa: E402
from forge.draft import prompts as P  # noqa: E402

SCN = {"sid": "s1", "title": "t", "playbook": "x", "lines": [{"id": "s1#0", "source": "journal", "message": "boom happened"}]}
OWNER = {"s1#0": "s1", "n#0": "noise", "o#0": "other"}


def res(**kw):
    base = {"loaded": True, "mode": "Warn", "playbook": "new_pb", "verbs": [], "matches": {"s1#0": ["new_pb"], "n#0": [], "o#0": []}}
    base.update(kw)
    return base


class ExtractTests(unittest.TestCase):
    def test_fence(self):
        self.assertEqual(P.extract("Sure\n```toml\n[playbook.a]\nx = 1\n```\nbye"), "[playbook.a]\nx = 1")

    def test_bare(self):
        self.assertTrue(P.extract("here: [playbook.a]\nx = 1").startswith("[playbook.a]"))

    def test_none(self):
        self.assertEqual(P.extract("no table here"), "")

    def test_prompt_mentions_rules(self):
        m = P.messages(SCN, "[playbook.e]", ["restart_unit"], ["mount_missing"])
        self.assertIn("restart_unit", m[1]["content"])
        self.assertIn("warn", m[1]["content"])


class ScoreTests(unittest.TestCase):
    def test_accept(self):
        self.assertTrue(J.score(res(), SCN, OWNER)["ok"])

    def test_not_loaded(self):
        r = J.score({"loaded": False, "error": "verb is not allowed"}, SCN, OWNER)
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "load")

    def test_not_warn(self):
        self.assertEqual(J.score(res(mode="Enforce"), SCN, OWNER)["stage"], "mode")

    def test_misses_target(self):
        r = J.score(res(matches={"s1#0": [], "n#0": []}), SCN, OWNER)
        self.assertEqual(r["stage"], "target")

    def test_false_alarm_on_noise(self):
        r = J.score(res(matches={"s1#0": ["new_pb"], "n#0": ["new_pb"]}), SCN, OWNER)
        self.assertEqual((r["ok"], r["stage"], r["false_count"]), (False, "false_alarm", 1))

    def test_bad_id(self):
        self.assertEqual(J.score(res(playbook="Bad-Id"), SCN, OWNER)["stage"], "id")


class CorpusTests(unittest.TestCase):
    def test_uncaught(self):
        corpus = [SCN, {"sid": "n", "title": "n", "playbook": "none", "lines": [{"id": "n#0", "source": "journal", "message": "x" * 9}]},
                  {"sid": "c", "title": "c", "playbook": "p", "lines": [{"id": "c#0", "source": "journal", "message": "y" * 9}]}]
        base = {"s1#0": [], "n#0": [], "c#0": ["p"]}
        self.assertEqual([s["sid"] for s in C.uncaught(corpus, base)], ["s1"])

    def test_board(self):
        b = {"run_id": "1", "flynnos_commit": "a" * 40, "corpus": {"scenarios": 2, "lines": 3},
             "targets": [{"sid": "s1", "title": "t", "expected": "x"}],
             "results": [{"sid": "s1", "model": "m", "ok": False, "stage": "target", "why": "none"}], "accepted": {}}
        self.assertIn("0 of 1 targets", J.board_md(b))


if __name__ == "__main__":
    unittest.main()
