"""Self-check for score stability (FT-1327; synthetic data only).

A Forge score is k out of n trials, drawn once per round. These tests pin the rules that tell a real
change from chance: Wilson intervals, a pooled rolling baseline, a regression only when the new interval
is clearly below it, flaky only beyond the interval, a deterministic mutant job, fixed per-case seeds, and
the headline counts of the five jobs the first round after kp #86 flagged.

    python3 -m unittest discover -s forge/tests -t .
"""
import os
import sys
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge import digest as D  # noqa: E402
from forge import morning as M  # noqa: E402
from forge import stats as ST  # noqa: E402
from forge.mutants import generate as MG  # noqa: E402
from forge.scrub_redteam import generate as SG  # noqa: E402
from forge.tests import test_digest as TD  # noqa: E402
from forge.tests import test_morning as TM  # noqa: E402

SHA_A, SHA_B, SHA_C = "a" * 40, "b" * 40, "c" * 40
JOB = "forge-tiny-classifier"
MUT = "forge-mutant-killers"
NOW = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)


class WilsonTests(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(ST.wilson(0, 0), (0.0, 1.0))
        lo, hi = ST.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=3)
        self.assertAlmostEqual(hi, 0.7634, places=3)
        lo, hi = ST.wilson(0, 16)  # nothing killed out of 16 is still compatible with about one in five
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.1936, places=3)
        lo, hi = ST.wilson(85, 100)
        self.assertAlmostEqual(lo, 0.7671, places=3)
        self.assertAlmostEqual(hi, 0.9069, places=3)

    def test_more_trials_a_narrower_interval(self):
        small, big = ST.wilson(5, 10), ST.wilson(500, 1000)
        self.assertLess(big[1] - big[0], (small[1] - small[0]) / 4)

    def test_clearly_below_needs_separated_intervals(self):
        base = (510, 600)                                   # 0.85, interval 0.82 to 0.88
        self.assertTrue(ST.clearly_below((60, 100), base))  # 0.60, up to 0.69
        self.assertFalse(ST.clearly_below((76, 100), base))  # 0.76 looks lower but its interval reaches 0.83
        self.assertFalse(ST.clearly_below((0, 0), base))     # nothing was tried
        self.assertTrue(ST.clearly_above((95, 100), (60, 100)))

    def test_separated_and_pool_and_text(self):
        self.assertTrue(ST.separated([(0, 100), (50, 100)]))
        self.assertFalse(ST.separated([(0, 10), (5, 10)]))   # ten trials each: both could be chance
        self.assertFalse(ST.separated([(5, 10)]))
        self.assertEqual(ST.pool([(1, 4), (2, 6)]), (3, 10))
        self.assertEqual(ST.text((85, 100)), "0.85 (0.77 to 0.91, n=100)")
        self.assertEqual(ST.text((0, 0)), "no trials")


class Rounds:
    """Rounds of one job through the digest, one by one, as in production."""

    def __init__(self, job=JOB):
        self.job, self.state, self.i = job, D.empty_state(), 0

    def add(self, files, sha=SHA_A, conclusion="success"):
        i = self.i
        self.i += 1
        note = TD.round_note(i, TD.hour(20, 1 + i))
        note["flynnos_sha"] = sha
        note["jobs"] = {self.job: {"kind": "fixed", "state": "ran", "conclusion": conclusion, "run_id": str(i), "minutes": 5.0}}
        run = TM.run(str(i), sha, files, conclusion)
        D.add_round(self.state, D.entry_from_round(note, {self.job: run}, self.state["last_score"], self.state.get("last_sha")))

    def classify(self, correct, n=100, sha=SHA_A):
        self.add(TM.classify({"n": n, "correct": correct}), sha)

    def finds(self):
        return {f["key"]: f for f in D.summarize(self.state, [])[0]}

    def digest(self):
        return D.make_digest(self.state, [], NOW)


class RegressionTests(unittest.TestCase):
    def baseline(self, per_round=85):
        r = Rounds()
        for _ in range(6):
            r.classify(per_round, sha=SHA_A)
        return r

    def test_a_round_clearly_below_the_baseline_is_a_regression(self):
        r = self.baseline()
        r.classify(60, sha=SHA_B)
        f = r.finds()[f"{JOB}:regression:accuracy"]
        self.assertEqual((f["kind"], f["count"], f["flaky"]), ("regression", 1, False))
        self.assertIn("0.60 (0.50 to 0.69, n=100)", f["detail"])
        self.assertIn("0.85 (0.82 to 0.88, n=600)", f["detail"])
        job = {j["name"]: j for j in r.digest()["jobs"]}[JOB]
        self.assertEqual(job["verdict"], "worse")
        self.assertEqual((job["baseline"]["n"], job["baseline"]["rounds"]), (600, 6))

    def test_a_lower_looking_round_that_could_be_chance_is_not(self):
        r = self.baseline()
        r.classify(76, sha=SHA_B)     # 9 points lower, interval 0.67 to 0.83: reaches the baseline's 0.82
        self.assertNotIn(f"{JOB}:regression:accuracy", r.finds())
        self.assertEqual({j["name"]: j for j in r.digest()["jobs"]}[JOB]["verdict"], "same")

    def test_the_baseline_is_pooled_not_the_previous_round(self):
        r = Rounds()
        for c in (80, 80, 80, 80, 80, 95):
            r.classify(c, sha=SHA_A)  # the last round before the new sha happens to be high
        r.classify(76, sha=SHA_B)     # 19 points under it (the old rule, tolerance 0.10, would call this a regression)
        self.assertNotIn(f"{JOB}:regression:accuracy", r.finds())

    def test_more_rounds_on_the_new_sha_make_it_clearer(self):
        r = self.baseline()
        r.classify(76, sha=SHA_B)
        self.assertNotIn(f"{JOB}:regression:accuracy", r.finds())
        for _ in range(2):
            r.classify(76, sha=SHA_B)  # 228 of 300 is 0.76 with a narrower interval, still below 0.85
        f = r.finds()[f"{JOB}:regression:accuracy"]
        self.assertEqual((f["count"], f["of"]), (3, 3))

    def test_a_drop_on_the_same_sha_is_never_a_regression(self):
        r = self.baseline()
        r.classify(60, sha=SHA_A)
        self.assertFalse([k for k in r.finds() if ":regression:" in k])

    def test_only_judged_jobs_are_checked_for_regression(self):
        self.assertIsNone(M.JOBS["forge-scrub-redteam"][5])
        self.assertIsNone(M.JOBS["forge-dialect-fuzz"][5])
        self.assertIsNotNone(M.JOBS[JOB][5])

    def test_a_job_without_a_baseline_is_new(self):
        r = Rounds()
        r.classify(60)
        self.assertEqual({j["name"]: j for j in r.digest()["jobs"]}[JOB]["verdict"], "new")
        self.assertIsNone({j["name"]: j for j in r.digest()["jobs"]}[JOB]["baseline"])

    def test_a_better_new_sha_is_better_not_a_find(self):
        r = Rounds()
        for _ in range(3):
            r.classify(60, sha=SHA_A)
        r.classify(90, sha=SHA_B)
        self.assertEqual({j["name"]: j for j in r.digest()["jobs"]}[JOB]["verdict"], "better")
        self.assertFalse([k for k in r.finds() if ":regression:" in k])

    def test_old_rounds_with_no_trial_count_are_left_out_of_the_baseline(self):
        r = Rounds()
        old = {"board.json": {"lines": 404, "test_lines": 113, "accepted": False, "eval": {"n": 100, "correct": 85}}}
        r.add(old, SHA_A)
        self.assertEqual(r.state["history"][0]["jobs"][JOB]["score"]["n"], 100)  # counts are recorded from now on
        del r.state["history"][0]["jobs"][JOB]["score"]["n"]
        del r.state["history"][0]["jobs"][JOB]["score"]["correct"]
        r.classify(60, sha=SHA_B)
        self.assertEqual({j["name"]: j for j in r.digest()["jobs"]}[JOB]["verdict"], "new")


class FlakyTests(unittest.TestCase):
    def test_moving_within_its_interval_is_not_flaky(self):
        r = Rounds()
        for c in (0, 5, 0, 5):
            r.classify(c, n=10)   # the first round after kp #86 would have filed this
        self.assertNotIn(f"{JOB}:flaky_metric:accuracy", r.finds())
        self.assertFalse({j["name"]: j for j in r.digest()["jobs"]}[JOB]["flaky_metric"])

    def test_moving_beyond_its_interval_on_one_sha_is_flaky(self):
        r = Rounds()
        for c in (50, 0, 50):
            r.classify(c, n=100)
        f = r.finds()[f"{JOB}:flaky_metric:accuracy"]
        self.assertEqual((f["kind"], f["flaky"], f["count"]), ("flaky_metric", True, 3))
        self.assertIn("intervals do not overlap", f["detail"])
        self.assertTrue({j["name"]: j for j in r.digest()["jobs"]}[JOB]["flaky_metric"])

    def test_two_shas_are_two_measurements(self):
        r = Rounds()
        r.classify(50, sha=SHA_A)
        r.classify(0, sha=SHA_B)
        self.assertNotIn(f"{JOB}:flaky_metric:accuracy", r.finds())


def mutants_board(killed, tasks=16, fixed=True):
    rows = [{"task": f"t{i}", "where": f"scrub.rs:{i}", "key": f"scrub.rs::f{i}::BinaryOperator::x", "result": "survives"} for i in range(3)]
    return {"board.json": {"totals": {"tasks": tasks, "killed_tasks": killed}, "rows": rows, "fixed_seeds": fixed}}


class DeterministicMutantsTests(unittest.TestCase):
    def test_the_same_number_every_time_is_not_flaky(self):
        r = Rounds(MUT)
        for _ in range(3):
            r.add(mutants_board(1), SHA_A)
        self.assertNotIn(f"{MUT}:flaky_metric:killed_rate", r.finds())

    def test_any_movement_on_one_sha_is_flaky_even_inside_the_interval(self):
        r = Rounds(MUT)
        r.add(mutants_board(1), SHA_A)
        r.add(mutants_board(0), SHA_A)   # 1 of 16 and 0 of 16 overlap, but this job must not move at all
        f = r.finds()[f"{MUT}:flaky_metric:killed_rate"]
        self.assertEqual(f["kind"], "flaky_metric")
        self.assertIn("deterministic", f["detail"])
        self.assertIn("timeout", f["detail"])

    def test_rounds_from_before_the_seeds_were_fixed_are_not_compared(self):
        r = Rounds(MUT)
        r.add(mutants_board(3, fixed=False), SHA_A)
        r.add(mutants_board(0, fixed=False), SHA_A)
        r.add(mutants_board(1), SHA_A)
        self.assertNotIn(f"{MUT}:flaky_metric:killed_rate", r.finds())

    def test_mutant_killers_runs_once_per_sha_like_the_other_fixed_jobs(self):
        from forge import round as RD
        self.assertEqual(RD.BY_NAME[MUT][2], "fixed")
        self.assertTrue(RD.BY_NAME[MUT][1])   # it tests flynnos: the key follows the flynnos sha
        self.assertNotEqual(RD.fixed_key(MUT, SHA_A, SHA_C), RD.fixed_key(MUT, SHA_B, SHA_C))
        self.assertNotEqual(RD.fixed_key(MUT, SHA_A, SHA_B), RD.fixed_key(MUT, SHA_A, SHA_C))
        self.assertEqual(RD.dispatch_inputs(MUT, {"round_id": "r1", "seed": 7, "publish": False, "flynnos_sha": SHA_A,
                                                  "kp_sha": SHA_C})["fixed_key"], RD.fixed_key(MUT, SHA_A, SHA_C))


class SeedTests(unittest.TestCase):
    def test_a_case_seed_follows_the_case_not_its_place_or_the_round(self):
        a0, a1 = MG.case_seed("task-a", 0), MG.case_seed("task-a", 1)
        self.assertEqual(a0, MG.case_seed("task-a", 0))
        self.assertEqual(a1, a0 + 1)
        self.assertNotEqual(a0, MG.case_seed("task-b", 0))
        self.assertTrue(0 < a0 < 2 ** 31)

    def test_fixed_seeds_ignore_the_round_seed(self):
        with unittest.mock.patch.dict(os.environ, {"FORGE_ROUND_SEED": "424242", "FORGE_FIXED_SEEDS": "0"}):
            self.assertEqual(SG.round_seed(), 424242)
            self.assertFalse(SG.fixed_seeds())
        with unittest.mock.patch.dict(os.environ, {"FORGE_ROUND_SEED": "424242", "FORGE_FIXED_SEEDS": "1"}):
            self.assertEqual(SG.round_seed(), 0)
            self.assertTrue(SG.fixed_seeds())
        with unittest.mock.patch.dict(os.environ, {"FORGE_ROUND_SEED": "424242"}, clear=False):
            os.environ.pop("FORGE_FIXED_SEEDS", None)
            self.assertEqual(SG.round_seed(), 424242)   # every other job keeps its fresh seed per round


class HeadlineCountTests(unittest.TestCase):
    """The five jobs the first round after kp #86 flagged now carry n and a Wilson interval."""

    def score(self, name, files):
        return M.collect({name: TM.run("1", SHA_A, files)}, None)[0][list(M.JOBS).index(name)]["score"]

    def test_dialect_overall(self):
        s = self.score("forge-dialect-fuzz", TM.dialect(0.9, 0))
        self.assertEqual((s["hit"], s["scored"]), (15, 15))
        self.assertEqual((s["rate"], s["ci_n"]), (1.0, 15))
        self.assertLess(s["ci_lo"], 0.85)

    def test_mutant_killed_rate(self):
        s = self.score(MUT, mutants_board(2))
        self.assertEqual((s["killed"], s["tasks"], s["ci_n"], s["fixed_seeds"]), (2, 16, 16, 1))
        self.assertEqual(M.counts(MUT, s), (2, 16))

    def test_playbook_drafter_accepted_rate(self):
        files = {"board.json": {"results": [{"ok": True}, {"ok": False}, {"ok": False}, {"ok": True}]}}
        s = self.score("forge-playbook-drafter", files)
        self.assertEqual((s["accepted_rate"], s["ci_n"]), (0.5, 4))

    def test_gym_is_per_trial_and_counts_refusals_and_skips_untrusted_cases(self):
        def seq(kind, trials, fixed):
            return {"kind": kind, "trials": trials, "fixed": fixed}
        files = {"evidence.json": {"cases": {
            "a": {"trusted": True, "best": None, "refused": 2,
                  "seqs": [seq("none", 1, 0), seq("ref", 1, 1), seq("model", 1, 1), seq("model", 1, 0)]},
            "b": {"trusted": True, "best": {"sid": "b.s0"}, "refused": 0, "seqs": [seq("none", 1, 0), seq("ref", 1, 1), seq("model", 1, 1)]},
            "c": {"trusted": False, "best": None, "refused": 5, "seqs": [seq("model", 1, 0)]}}}}
        s = self.score("forge-repair-gym", files)
        self.assertEqual((s["trials_fixed"], s["trials"]), (2, 5))   # 3 model trials + 2 refused; case c is left out
        self.assertEqual(s["fixed_rate"], 0.4)
        self.assertEqual((s["fixed_cases"], s["cases"]), (1, 3))

    def test_gym_without_sequences_falls_back_to_cases(self):
        s = self.score("forge-repair-gym", TM.gym({"a": ["s"], "b": None, "c": None}))
        self.assertEqual(s["fixed_rate"], 0.3333)
        self.assertNotIn("ci_n", s)

    def test_rule_builder_is_per_proposal(self):
        res = [{"spec": "s1", "ok": True}, {"spec": "s1", "ok": False}, {"spec": "s2", "ok": False}, {"spec": "s2", "ok": False}]
        s = self.score("forge-rule-builder", {"board.json": {"results": res, "accepted": {"s1": {}}}})
        self.assertEqual((s["accepted_rate"], s["proposals_ok"], s["proposals"]), (0.25, 1, 4))
        self.assertEqual((s["accepted"], s["specs"]), (1, 2))

    def test_the_digest_job_entry_carries_the_interval(self):
        r = Rounds()
        r.classify(30, n=113)
        job = {j["name"]: j for j in r.digest()["jobs"]}[JOB]
        self.assertEqual(job["score"]["ci_n"], 113)
        self.assertTrue(job["score"]["ci_lo"] < job["score"]["rate"] < job["score"]["ci_hi"])
        md = D.render_md(r.digest())
        self.assertIn("Headline rate of the latest round (95% interval, n)", md)
        self.assertIn(f"{JOB} accuracy: 0.27 (", md)
        self.assertIn("no baseline yet", md)


if __name__ == "__main__":
    unittest.main()
