"""Unit tests for Forge job G (no model, no Rust): labels, trust, the lesson, the board."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.classify import corpus as C  # noqa: E402
from forge.classify import judge as J  # noqa: E402
from forge.classify import prompts as P  # noqa: E402


def ln(i, truth, split="train", msg="some log message here"):
    return {"id": i, "source": "journal", "message": msg, "truth": truth, "split": split}


class PromptTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(P.parse('["disk", "Noise"]', 2), ["disk", "noise"])

    def test_parse_rejects(self):
        self.assertIsNone(P.parse("nothing", 1))
        self.assertIsNone(P.parse('["disk"]', 2))
        self.assertIsNone(P.parse('["pizza"]', 1))


class CorpusTests(unittest.TestCase):
    def test_split_is_stable(self):
        self.assertEqual(C.split_of("a#0", 0.3), C.split_of("a#0", 0.3))
        sides = {C.split_of(f"x#{i}", 0.3) for i in range(200)}
        self.assertEqual(sides, {"train", "test"})

    def test_seed_lines(self):
        t = 'case!(a, ev(Source::Kmsg, "EXT4-fs error on sdb1"), ev(Source::Kmsg, "EXT4-fs error on sdb1"))'
        s = C.seed_lines(t)
        self.assertEqual(len(s), 1)
        self.assertEqual((s[0]["source"], s[0]["split"], s[0]["truth"]), ("kmsg", "unlabelled", None))


class JudgeTests(unittest.TestCase):
    def test_agreed(self):
        rows = [{"id": "a", "ask": 0, "label": "disk"}, {"id": "a", "ask": 1, "label": "disk"},
                {"id": "b", "ask": 0, "label": "disk"}, {"id": "b", "ask": 1, "label": "noise"},
                {"id": "c", "ask": 0, "label": "disk"}]
        self.assertEqual(J.agreed(rows), {"a": "disk"})

    def test_reliable_and_lesson(self):
        lines = [ln(f"d{i}", "disk") for i in range(4)] + [ln("n0", "network"), ln("n1", "network"), ln("n2", "network"),
                 ln("t0", "disk", "test"), ln("u0", None, "unlabelled"), ln("u1", None, "unlabelled")]
        taught = {f"d{i}": "disk" for i in range(4)}
        taught.update({"n0": "disk", "n1": "disk", "n2": "disk", "t0": "disk", "u0": "disk", "u1": "network"})
        ok, stat = J.reliable(lines, taught, 0.7)
        # disk: 5 right of 8 named (d0-3, t0 right; n0-2 wrong) -> 0.625 < 0.7 => not reliable
        self.assertEqual(ok, set())
        taught["n0"] = taught["n1"] = taught["n2"] = "network"
        ok, _ = J.reliable(lines, taught, 0.7)
        self.assertEqual(ok, {"disk", "network"})
        rows = J.lesson(lines, taught, ok)
        ids = {l["id"] for _, l in rows}
        self.assertNotIn("t0", ids)  # held-out never trains
        self.assertIn("u0", ids)  # unlabelled lines join when reliable

    def test_lesson_requires_truth_on_train(self):
        lines = [ln("a", "disk")]
        self.assertEqual(J.lesson(lines, {"a": "network"}, {"network"}), [])

    def test_wilson(self):
        lo, hi = J.wilson(8, 10)
        self.assertTrue(0.4 < lo < 0.8 < hi < 1.0)

    def test_board(self):
        b = {"run_id": "1", "lines": 10, "test_lines": 3, "teacher_agreed": 5, "reliable_classes": ["disk"],
             "teacher_precision": {"disk": [3, 4]}, "lesson_rows": 4, "accepted": False, "note": "too small"}
        self.assertIn("reliable classes", J.board_md(b))


if __name__ == "__main__":
    unittest.main()
