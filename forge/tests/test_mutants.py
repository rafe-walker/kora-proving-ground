"""Unit tests for Forge job B's planning, picking and board (no model, no
Rust, no network).

    python3 -m unittest discover -s forge/tests -t .
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.mutants import judge as J  # noqa: E402
from forge.mutants import pick as K  # noqa: E402
from forge.mutants import plan as PL  # noqa: E402


def rec(i, file="crates/kora-core/src/scrub.rs", line=1, genre="BinaryOperator", fn_lines=10, tokens=500, io=()):
    return {"id": f"t{i}", "file": file, "line": line, "mutant_genre": genre, "in_test_code": False,
            "prompt_tokens_trimmed": tokens, "features": {"fn_lines": fn_lines, "touches_io": list(io), "in_main_rs": False}}


class PlanTests(unittest.TestCase):
    def test_pins_are_valid(self):
        p = PL.pins()
        self.assertIn("scrub", p["targets"])

    def test_defaults_cover_all_targets(self):
        r = PL.check("", "qwen35-4b", "6", "2", "")
        self.assertIn("crates/kora-core/src/scrub.rs", r["files"])
        self.assertEqual(r["packages"], ["kora-core", "tentacle-act"])

    def test_unknown_target_and_bad_numbers(self):
        for args in (("nope", "qwen35-4b", "6", "2", ""), ("scrub", "qwen35-4b", "0", "2", ""),
                     ("scrub", "qwen35-4b", "6", "99", ""), ("scrub", "qwen35-4b", "6", "2", "8/8"),
                     ("scrub", "no-such-model", "6", "2", ""), ("scrub; rm", "qwen35-4b", "6", "2", "")):
            with self.assertRaises(ValueError):
                PL.check(*args)


class PickTests(unittest.TestCase):
    def test_filters(self):
        recs = [rec(1), rec(2, io=["fs"], line=2), rec(3, fn_lines=90, line=3), rec(4, tokens=5000, line=4),
                rec(5, genre="Other", line=5)]
        self.assertEqual([r["id"] for r in K.pick(recs, 10)], ["t1"])

    def test_one_per_line_and_round_robin(self):
        recs = [rec(1, line=1), rec(2, line=1), rec(3, line=2), rec(4, file="crates/kora-core/src/drain.rs", line=1)]
        got = [r["id"] for r in K.pick(recs, 3)]
        self.assertEqual(len(got), 3)
        self.assertIn("t4", got)
        self.assertNotIn("t2", got)

    def test_deterministic(self):
        recs = [rec(i, line=i) for i in range(20)]
        self.assertEqual(K.pick(recs, 5), K.pick(list(reversed(recs)), 5))


class BoardTests(unittest.TestCase):
    def test_wilson(self):
        lo, hi = J.wilson(0, 0)
        self.assertEqual((lo, hi), (0.0, 1.0))
        lo, hi = J.wilson(5, 10)
        self.assertTrue(0.2 < lo < 0.5 < hi < 0.8)

    def test_board_md(self):
        board = {"run_id": "1", "flynnos_commit": "a" * 40, "smoke_commit": "b" * 40, "files": ["x.rs"],
                 "mutants": {"total": 10, "missed": 3, "picked": 2},
                 "models": {"m": {"replies": 4, "extracted": 4, "scanned": 3, "accepted": 1}},
                 "stages": {"accepted": 1, "scan": 1}, "rows": [{"task": "t1", "where": "scrub.rs:3", "result": "killed", "by": "m/s0"}],
                 "patch": {"tests": 1, "files": ["a.rs"], "skipped": [], "suites_ok": True},
                 "totals": {"tasks": 2, "killed_tasks": 1, "replies": 4, "accepted_replies": 1}}
        md = J.board_md(board)
        self.assertIn("1 of 2 picked mutants", md)
        self.assertIn("| m | 4 | 4 | 3 | 1 |", md)

    def test_read_jsonl(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.jsonl"
            p.write_text(json.dumps({"a": 1}) + "\n\n", encoding="utf-8")
            self.assertEqual(J.read_jsonl([p]), [{"a": 1}])


if __name__ == "__main__":
    unittest.main()
