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

from forge.mutants import baseline as BL  # noqa: E402
from forge.mutants import judge as J  # noqa: E402
from forge.mutants import merge as M  # noqa: E402
from forge.mutants import pick as K  # noqa: E402
from forge.mutants import plan as PL  # noqa: E402


def rec(i, file="crates/kora-core/src/scrub.rs", line=1, genre="BinaryOperator", fn_lines=10, tokens=500, io=()):
    return {"id": f"t{i}", "file": file, "line": line, "mutant_genre": genre, "in_test_code": False,
            "prompt_tokens_trimmed": tokens, "features": {"fn_lines": fn_lines, "touches_io": list(io), "in_main_rs": False}}


BASELINE_SLOW = """Found 96 mutants to test
OUT  Unmutated baseline in 19s build + 60s test
 wait_for_device_is_capped_and_runs_nothing ... ok

result: Timeout
"""


class BaselineTimeoutTests(unittest.TestCase):
    """FT-1299: a baseline that only ran out of time is not "flynnos did not build"."""

    def test_a_timed_out_baseline_is_told_apart(self):
        self.assertTrue(BL.baseline_timed_out(BASELINE_SLOW))

    def test_a_failed_baseline_is_not_a_timeout(self):
        self.assertFalse(BL.baseline_timed_out(BASELINE_SLOW.replace("Timeout", "Failure")))
        self.assertFalse(BL.baseline_timed_out("error[E0432]: unresolved import\nERROR cargo build failed"))
        self.assertFalse(BL.baseline_timed_out(""))
        self.assertFalse(BL.baseline_timed_out(None))

    def test_a_mutant_timeout_after_the_baseline_is_not_the_baseline(self):
        text = "OUT  Unmutated baseline in 19s build + 20s test\nresult: Success\ncaught   scrub.rs:1\nresult: Timeout\n"
        self.assertFalse(BL.baseline_timed_out(text))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "run.log"
            p.write_text(BASELINE_SLOW, encoding="utf-8")
            self.assertEqual(BL.main([str(p)]), 0)
            p.write_text("result: Success\n", encoding="utf-8")
            self.assertEqual(BL.main([str(p)]), 1)
            self.assertEqual(BL.main([str(Path(d) / "missing.log")]), 1)
            self.assertEqual(BL.main([]), 2)

    def test_a_baseline_timeout_shard_counts_as_failed_not_as_flynnos_failing(self):
        with tempfile.TemporaryDirectory() as d:
            sh = Path(d) / "shards" / "forge-mutants-shard-0"
            sh.mkdir(parents=True)
            (sh / "shard.json").write_text(json.dumps({"shard": 0, "of": 1, "exit_code": 4, "status": "baseline_timeout",
                                                       "partial": False, "baseline_failed": False, "minutes": 5}), encoding="utf-8")
            s = M.merge(Path(d) / "shards", [0], Path(d) / "out")
            self.assertFalse(s["baseline_failed"])
            self.assertEqual(s["shards_failed"], 1)


class PlanTests(unittest.TestCase):
    def test_pins_are_valid(self):
        p = PL.pins()
        self.assertIn("scrub", p["targets"])

    def test_defaults_cover_all_targets(self):
        r = PL.check("", "qwen35-4b", "6", "2", "")
        self.assertIn("crates/kora-core/src/scrub.rs", r["files"])
        self.assertEqual(r["packages"], ["kora-core", "tentacle-act"])

    def test_generate_matrix_is_cut_into_legs(self):
        r = PL.check("scrub", "qwen35-4b", "6", "2", "")
        self.assertEqual([(x["model"], x["part"], x["parts"]) for x in r["matrix"]["include"]],
                         [("qwen35-4b", k, PL.GENERATE_LEGS) for k in range(PL.GENERATE_LEGS)])

    def test_unknown_target_and_bad_numbers(self):
        for args in (("scrub", "qwen35-4b", "6", "2", "", "0"), ("scrub", "qwen35-4b", "6", "2", "", "99"),
                     ("scrub", "qwen35-4b", "6", "2", "", "x"), ("nope", "qwen35-4b", "6", "2", ""), ("scrub", "qwen35-4b", "0", "2", ""),
                     ("scrub", "qwen35-4b", "6", "99", ""), ("scrub", "qwen35-4b", "6", "2", "8/8"),
                     ("scrub", "no-such-model", "6", "2", ""), ("scrub; rm", "qwen35-4b", "6", "2", "")):
            with self.assertRaises(ValueError):
                PL.check(*args)


    def test_shard_matrix(self):
        r = PL.check("scrub", "qwen35-4b", "6", "2", "")
        self.assertEqual(r["shard_matrix"], {"include": [{"k": k, "n": 24} for k in range(24)]})
        r = PL.check("scrub", "qwen35-4b", "6", "2", "", "3")
        self.assertEqual(r["shard_matrix"], {"include": [{"k": 0, "n": 3}, {"k": 1, "n": 3}, {"k": 2, "n": 3}]})

    def test_cap_minutes(self):
        self.assertEqual(PL.check("scrub", "qwen35-4b", "6", "2", "")["cap_minutes"], 35)
        self.assertEqual(PL.check("scrub", "qwen35-4b", "6", "2", "", "", "10")["cap_minutes"], 10)
        with self.assertRaises(ValueError):
            PL.check("scrub", "qwen35-4b", "6", "2", "", "", "200")

    def test_one_slice_wins_over_shards(self):
        r = PL.check("scrub", "qwen35-4b", "6", "2", "2/5", "8")
        self.assertEqual(r["shard_matrix"], {"include": [{"k": 2, "n": 5}]})
        self.assertEqual(r["shard"], "2/5")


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


def outcome(line, summary, file="crates/kora-core/src/scrub.rs", repl="replace f -> bool with true", diff=True):
    m = {"package": "kora-core", "file": file, "function": {"function_name": "f", "return_type": "-> bool"},
         "span": {"start": {"line": line, "column": 5}, "end": {"line": line, "column": 9}},
         "replacement": repl, "genre": "FnValue"}
    o = {"scenario": {"Mutant": m}, "summary": summary, "phase_results": []}
    if diff:
        o["diff_path"] = f"diff/{file.split('/')[-1]}_line_{line}.diff"
    return o


def write_shard(root, k, outcomes, partial=False, status=None, baseline_failed=False, with_out=True):
    d = Path(root) / f"forge-mutants-shard-{k}"
    d.mkdir(parents=True)
    meta = {"shard": k, "of": 3, "partial": partial, "baseline_failed": baseline_failed, "minutes": 20 + k,
            "status": status or ("partial" if partial else "ok")}
    (d / "shard.json").write_text(json.dumps(meta), encoding="utf-8")
    if with_out:
        mo = d / "mutants.out"
        (mo / "diff").mkdir(parents=True)
        base = {"scenario": "Baseline", "summary": "Success"}
        (mo / "outcomes.json").write_text(json.dumps({"outcomes": [base] + outcomes}), encoding="utf-8")
        for o in outcomes:
            if o.get("diff_path"):
                (mo / o["diff_path"]).write_text(f"--- a\n+++ b\n@@ {o['summary']} @@\n", encoding="utf-8")
    return d


class MergeTests(unittest.TestCase):
    def three_shards(self, root):
        # shard 0 finished; shard 1 was cut by its time cap (partial); shard 2 finished.
        # Mutant at line 30 turns up in shards 0 and 1 (a repeated run): kept once.
        write_shard(root, 0, [outcome(10, "CaughtMutant"), outcome(20, "MissedMutant"), outcome(30, "Timeout")])
        write_shard(root, 1, [outcome(30, "MissedMutant"), outcome(40, "Unviable")], partial=True)
        write_shard(root, 2, [outcome(50, "CaughtMutant"), outcome(60, "MissedMutant", file="crates/kora-core/src/drain.rs")])

    def test_totals_and_dedupe(self):
        with tempfile.TemporaryDirectory() as t:
            self.three_shards(Path(t) / "in")
            s = M.merge(Path(t) / "in", 3, Path(t) / "out")
            # 7 outcomes in, line 30 twice: 6 distinct
            self.assertEqual((s["total"], s["caught"], s["missed"], s["timeouts"], s["unviable"]), (6, 2, 3, 0, 1))
            self.assertEqual(s["tested"], 5)
            self.assertEqual((s["shards_partial"], s["shards_failed"], s["baseline_failed"]), (1, 0, False))
            self.assertEqual([x["partial"] for x in s["shards"]], [False, True, False])

    def test_survivor_wins_a_disagreement(self):
        with tempfile.TemporaryDirectory() as t:
            self.three_shards(Path(t) / "in")
            M.merge(Path(t) / "in", 3, Path(t) / "out")
            data = json.loads((Path(t) / "out/mutants.out/outcomes.json").read_text())
            line30 = [o for o in data["outcomes"] if o["scenario"]["Mutant"]["span"]["start"]["line"] == 30]
            self.assertEqual([o["summary"] for o in line30], ["MissedMutant"])

    def test_shape_for_extract_tasks(self):
        with tempfile.TemporaryDirectory() as t:
            self.three_shards(Path(t) / "in")
            M.merge(Path(t) / "in", 3, Path(t) / "out")
            mo = Path(t) / "out/mutants.out"
            data = json.loads((mo / "outcomes.json").read_text())
            missed = [o for o in data["outcomes"] if o["summary"] == "MissedMutant"]
            for o in missed:  # every survivor's diff is readable at its diff_path, as extract_tasks reads it
                self.assertIn("MissedMutant", (mo / o["diff_path"]).read_text())
            self.assertEqual(len((mo / "missed.txt").read_text().splitlines()), 3)
            self.assertEqual(len((mo / "caught.txt").read_text().splitlines()), 2)
            # pick.py's summary reads the same file
            tasks, out = Path(t) / "tasks.jsonl", Path(t) / "picked.jsonl"
            tasks.write_text("", encoding="utf-8")
            K.main(["--tasks", str(tasks), "--count", "1", "--out", str(out), "--mutants-out", str(mo),
                    "--summary", str(Path(t) / "sum.json")])
            sm = json.loads((Path(t) / "sum.json").read_text())
            self.assertEqual((sm["total"], sm["missed"], sm["caught"], sm["unviable"]), (6, 3, 2, 1))

    def test_keys_are_stable(self):
        a, b = outcome(30, "CaughtMutant"), outcome(30, "MissedMutant")
        self.assertEqual(M.mutant_key(a["scenario"]["Mutant"]), M.mutant_key(b["scenario"]["Mutant"]))
        self.assertNotEqual(M.mutant_key(a["scenario"]["Mutant"]), M.mutant_key(outcome(31, "CaughtMutant")["scenario"]["Mutant"]))
        self.assertNotEqual(M.mutant_key(a["scenario"]["Mutant"]),
                            M.mutant_key(outcome(30, "CaughtMutant", file="crates/kora-core/src/drain.rs")["scenario"]["Mutant"]))
        with tempfile.TemporaryDirectory() as t:
            self.three_shards(Path(t) / "in")
            M.merge(Path(t) / "in", 3, Path(t) / "out1")
            M.merge(Path(t) / "in", 3, Path(t) / "out2")
            k1 = [o["key"] for o in json.loads((Path(t) / "out1/mutants.out/outcomes.json").read_text())["outcomes"]]
            k2 = [o["key"] for o in json.loads((Path(t) / "out2/mutants.out/outcomes.json").read_text())["outcomes"]]
            self.assertEqual(k1, k2)
            self.assertEqual(len(set(k1)), 6)

    def test_missing_and_failed_shards_are_counted(self):
        with tempfile.TemporaryDirectory() as t:
            write_shard(Path(t) / "in", 0, [outcome(10, "MissedMutant")])
            write_shard(Path(t) / "in", 1, [], status="error", with_out=False)
            s = M.merge(Path(t) / "in", 3, Path(t) / "out")  # shard 2 never uploaded
            self.assertEqual((s["total"], s["missed"], s["shards_failed"]), (1, 1, 2))
            self.assertEqual([x["status"] for x in s["shards"]], ["ok", "error", "missing"])

    def test_one_planned_slice(self):
        with tempfile.TemporaryDirectory() as t:
            write_shard(Path(t) / "in", 2, [outcome(10, "CaughtMutant")])
            s = M.merge(Path(t) / "in", [2], Path(t) / "out")  # a single slice 2/5 was planned
            self.assertEqual((s["total"], s["shards_failed"], len(s["shards"])), (1, 0, 1))

    def test_lone_artifact_has_no_subfolder(self):
        with tempfile.TemporaryDirectory() as t:
            d = write_shard(Path(t) / "x", 3, [outcome(10, "MissedMutant")], partial=True)
            args = ["--shards", str(d), "--expected", "3", "--out", str(Path(t) / "out"), "--github-output", str(Path(t) / "gh")]
            self.assertEqual(M.main(args), 0)  # "3" is shard number 3, not a count
            s = json.loads((Path(t) / "out/mutants.out/outcomes.json").read_text())
            self.assertEqual(len(s["outcomes"]), 1)
            self.assertIn("partial=true", (Path(t) / "gh").read_text())

    def test_baseline_failure_fails_the_run(self):
        with tempfile.TemporaryDirectory() as t:
            self.three_shards(Path(t) / "in")
            write_shard(Path(t) / "in", 3, [], status="baseline_failed", baseline_failed=True, with_out=False)
            args = ["--shards", str(Path(t) / "in"), "--expected", "0,1,2,3", "--out", str(Path(t) / "out"), "--github-output", str(Path(t) / "gh")]
            self.assertEqual(M.main(args), 4)
            self.assertIn("baseline_failed=true", (Path(t) / "gh").read_text())

    def test_nothing_tested_is_an_error_and_partial_is_ok(self):
        with tempfile.TemporaryDirectory() as t:
            write_shard(Path(t) / "none", 0, [], status="error", with_out=False)
            self.assertEqual(M.main(["--shards", str(Path(t) / "none"), "--expected", "0", "--out", str(Path(t) / "o1"),
                                     "--github-output", str(Path(t) / "gh1")]), 1)
            self.three_shards(Path(t) / "in")
            self.assertEqual(M.main(["--shards", str(Path(t) / "in"), "--expected", "0,1,2", "--out", str(Path(t) / "o2"),
                                     "--github-output", str(Path(t) / "gh2")]), 0)
            self.assertIn("partial=true", (Path(t) / "gh2").read_text())


class GenerateLegTests(unittest.TestCase):
    def test_legs_cover_every_task_once(self):
        recs = list(range(16))
        legs = [recs[k::PL.GENERATE_LEGS] for k in range(PL.GENERATE_LEGS)]
        self.assertEqual(sorted(x for leg in legs for x in leg), recs)
        self.assertTrue(all(len(leg) == 4 for leg in legs))
