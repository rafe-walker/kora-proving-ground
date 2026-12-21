"""Self-check for the Forge round dispatcher (synthetic data only, no GitHub).

A fake GitHub plays the runs: each dispatched job shows up, runs a few polls and
completes. What is checked: the concurrency budget, the sha and seed each job gets,
fixed jobs skipped once per key, a merge during the round, a run that never shows up,
the kill switch, the double-dispatch guard and the backstop.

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

from forge import round as RD  # noqa: E402
from forge.scrub_redteam import generate as GEN  # noqa: E402

SHA = "a" * 40
SHA2 = "b" * 40
KP = "c" * 40


class FakeGh:
    def __init__(self, run_polls=3, fixed_done=(), main=None, never=()):
        self.tick = 0
        self.run_polls = run_polls
        self.dispatched = []      # (tick, workflow, inputs)
        self.runs = {}            # id -> dict
        self.fixed_done = set(fixed_done)
        self.main = main or (lambda tick: SHA)
        self.never = set(never)
        self.cancelled = []
        self.peak = 0
        self.next_id = 100
        self.active = None        # None: GitHub will not say; else f(gh, run_id) -> jobs queued or running

    def main_sha(self):
        return self.main(self.tick)

    def dispatch(self, workflow, inputs):
        self.dispatched.append((self.tick, workflow, dict(inputs)))
        name = workflow[:-4]
        if name in self.never:
            return
        self.next_id += 1
        title = f"{name} [{inputs['round_id']}]" + (f" [key {inputs['fixed_key']}]" if "fixed_key" in inputs else "")
        self.runs[self.next_id] = {"databaseId": self.next_id, "displayTitle": title, "status": "queued",
                                   "conclusion": "", "born": self.tick, "name": name,
                                   "createdAt": "2026-12-20T10:00:00Z", "updatedAt": "2026-12-20T10:12:00Z"}

    def cancel(self, run_id):
        self.cancelled.append(run_id)

    def active_jobs(self, run_id):
        return None if self.active is None else self.active(self, run_id)

    def list_runs(self, workflow=None, event=None, status=None, limit=100):
        if workflow and status == "success":
            name = workflow[:-4]
            return [{"databaseId": 1, "displayTitle": f"{name} [r1] [key {k}]"} for k in self.fixed_done]
        for r in self.runs.values():
            age = self.tick - r["born"]
            if age >= self.run_polls and r["status"] != "completed":
                r.update(status="completed", conclusion="success")
            elif age >= 1 and r["status"] == "queued":
                r["status"] = "in_progress"
        active = [r for r in self.runs.values() if r["status"] != "completed"]
        self.peak = max(self.peak, sum(RD.BY_NAME[r["name"]][3] for r in active))
        return list(self.runs.values())


def cfg(**kw):
    c = {"round_id": "r202612201000-aaaaaaa", "seed": 424242, "flynnos_sha": SHA, "kp_sha": KP, "publish": False}
    c.update(kw)
    return c


def play(gh, **kw):
    def sleep(_s):
        gh.tick += 1
    clock = lambda: gh.tick * RD.POLL_SECONDS  # noqa: E731
    return RD.run_round(gh, cfg(**kw), sleep=sleep, clock=clock, log=lambda *_: None)


class PlanTests(unittest.TestCase):
    def test_every_job_is_listed_once_with_a_known_kind(self):
        names = [j[0] for j in RD.JOBS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual({j[2] for j in RD.JOBS}, {"random", "fixed"})
        from forge import morning as M
        self.assertEqual(set(names), set(M.JOBS))   # the digest reads exactly these jobs

    def test_fixed_jobs_skip_once_per_key(self):
        run, skipped = RD.plan_jobs(SHA, KP, lambda n, k: False)
        self.assertEqual(len(run), len(RD.JOBS))
        self.assertEqual(run[0], "forge-mutant-killers")          # heaviest first
        key = RD.fixed_key("forge-root-cause", SHA, KP)
        run, skipped = RD.plan_jobs(SHA, KP, lambda n, k: (n, k) == ("forge-root-cause", key))
        self.assertNotIn("forge-root-cause", run)
        self.assertEqual(skipped["forge-root-cause"]["state"], "skipped_fixed")
        self.assertEqual(skipped["forge-root-cause"]["conclusion"], "skipped")

    def test_random_jobs_are_never_skipped(self):
        run, skipped = RD.plan_jobs(SHA, KP, lambda n, k: True)
        self.assertEqual({n for n, j in skipped.items()}, {j[0] for j in RD.JOBS if j[2] == "fixed"})
        self.assertEqual(len(run), sum(1 for j in RD.JOBS if j[2] == "random"))

    def test_fixed_key_depends_on_flynnos_only_where_the_job_tests_it(self):
        self.assertNotEqual(RD.fixed_key("forge-tiny-classifier", SHA, KP), RD.fixed_key("forge-tiny-classifier", SHA2, KP))
        self.assertEqual(RD.fixed_key("forge-root-cause", SHA, KP), RD.fixed_key("forge-root-cause", SHA2, KP))
        self.assertNotEqual(RD.fixed_key("forge-root-cause", SHA, KP), RD.fixed_key("forge-root-cause", SHA, "d" * 40))

    def test_dispatch_inputs(self):
        i = RD.dispatch_inputs("forge-scrub-redteam", cfg())
        self.assertEqual((i["flynnos_ref"], i["round_seed"], i["round_id"], i["publish"]), (SHA, 424242, "r202612201000-aaaaaaa", "false"))
        self.assertNotIn("fixed_key", i)
        i = RD.dispatch_inputs("forge-root-cause", cfg(publish=True))
        self.assertNotIn("flynnos_ref", i)            # that workflow has no such input
        self.assertEqual((i["fixed_key"], i["publish"]), (RD.fixed_key("forge-root-cause", SHA, KP), "true"))

    def test_round_id_shape(self):
        rid = RD.new_round_id(SHA, datetime(2026, 12, 20, 10, 5, tzinfo=timezone.utc))
        self.assertEqual(rid, "r202612201005-aaaaaaa")
        self.assertRegex(rid, RD.ROUND_ID)


class DynamicWeightTests(unittest.TestCase):
    def test_a_job_that_finished_its_parallel_part_frees_its_slots(self):
        # Every run reports one job left after its second poll: the next jobs start sooner.
        def active(gh, run_id):
            return 1 if gh.tick - gh.runs[run_id]["born"] >= 2 else 99
        slow, fast = FakeGh(run_polls=6), FakeGh(run_polls=6)
        fast.active = active
        play(slow)
        play(fast)
        self.assertLess(max(t for t, *_ in fast.dispatched), max(t for t, *_ in slow.dispatched))

    def test_a_job_never_counts_for_more_than_its_weight_or_less_than_one(self):
        st = {"state": "running", "run_id": 7, "weight": 12}
        gh = FakeGh()
        gh.active = lambda g, r: 50
        self.assertEqual(RD.current_weight(gh, st), 12)
        gh.active = lambda g, r: 0
        self.assertEqual(RD.current_weight(gh, st), 1)
        gh.active = lambda g, r: 4
        self.assertEqual(RD.current_weight(gh, st), 4)

    def test_no_answer_or_an_error_means_the_full_weight(self):
        st = {"state": "running", "run_id": 7, "weight": 12}
        gh = FakeGh()
        self.assertEqual(RD.current_weight(gh, st), 12)

        def boom(g, r):
            raise RuntimeError("502")
        gh.active = boom
        self.assertEqual(RD.current_weight(gh, st), 12)
        self.assertEqual(RD.current_weight(gh, {"state": "dispatched", "run_id": None, "weight": 12}), 12)

    def test_the_budget_fits_the_account(self):
        self.assertLessEqual(RD.BUDGET + 1, 20)   # this job is the one more
        self.assertLessEqual(RD.BY_NAME["forge-mutant-killers"][3] + RD.BY_NAME["forge-scrub-redteam"][3], RD.BUDGET)


class RoundTests(unittest.TestCase):
    def test_budget_is_never_exceeded_and_everything_runs(self):
        gh = FakeGh()
        jobs, stale = play(gh)
        self.assertFalse(stale)
        self.assertLessEqual(gh.peak, RD.BUDGET)
        self.assertEqual(len(gh.dispatched), len(RD.JOBS))
        self.assertTrue(all(j["state"] == "ran" and j["conclusion"] == "success" for j in jobs.values()))
        self.assertTrue(all(j["minutes"] == 12.0 for j in jobs.values()))
        # every job got the same sha, round id and seed
        self.assertEqual({d[2]["round_seed"] for d in gh.dispatched}, {424242})
        self.assertEqual({d[2]["flynnos_ref"] for d in gh.dispatched if "flynnos_ref" in d[2]}, {SHA})
        self.assertEqual(list(jobs), [j[0] for j in RD.JOBS])

    def test_the_heaviest_job_starts_first(self):
        gh = FakeGh()
        play(gh)
        self.assertEqual(gh.dispatched[0][1], "forge-mutant-killers.yml")

    def test_a_fixed_job_with_a_finished_key_is_not_dispatched(self):
        key = RD.fixed_key("forge-source-mining", SHA, KP)
        gh = FakeGh(fixed_done=[key])
        jobs, _ = play(gh)
        self.assertNotIn("forge-source-mining.yml", [d[1] for d in gh.dispatched])
        self.assertEqual(jobs["forge-source-mining"]["state"], "skipped_fixed")

    def test_a_merge_stops_new_jobs_and_the_round_ends(self):
        gh = FakeGh(main=lambda tick: SHA if tick < 2 else SHA2)
        jobs, stale = play(gh)
        self.assertTrue(stale)
        states = {j["state"] for j in jobs.values()}
        self.assertIn("skipped_stale", states)
        self.assertLess(len(gh.dispatched), len(RD.JOBS))
        # what was running finished
        self.assertTrue(all(j["conclusion"] == "success" for j in jobs.values() if j["state"] == "ran"))

    def test_a_run_that_never_appears_does_not_hold_the_round(self):
        gh = FakeGh(never=["forge-root-cause"])
        jobs, _ = play(gh)
        self.assertEqual(jobs["forge-root-cause"]["state"], "never_started")
        self.assertEqual(jobs["forge-root-cause"]["conclusion"], "never_started")

    def test_a_failed_job_is_recorded_not_raised(self):
        gh = FakeGh()
        orig = gh.list_runs

        def lr(**kw):
            rs = orig(**kw)
            for r in rs:
                if r.get("name") == "forge-dialect-fuzz" and r.get("status") == "completed":
                    r["conclusion"] = "failure"
            return rs
        gh.list_runs = lr
        jobs, _ = play(gh)
        self.assertEqual(jobs["forge-dialect-fuzz"]["conclusion"], "failure")


class SeedTests(unittest.TestCase):
    def test_round_seed_reaches_the_sampler_and_bad_values_are_ignored(self):
        with unittest.mock.patch.dict(os.environ, {"FORGE_ROUND_SEED": "424242"}):
            self.assertEqual(GEN.round_seed(), 424242)
        for bad in ("", "-1", "1; rm -rf", "x" * 5, "9" * 30):
            with unittest.mock.patch.dict(os.environ, {"FORGE_ROUND_SEED": bad}):
                self.assertEqual(GEN.round_seed(), 0, bad)


class ChainTests(unittest.TestCase):
    def test_kill_switch(self):
        self.assertFalse(RD.next_decision("off", [])[0])
        self.assertFalse(RD.next_decision(" OFF ", [])[0])
        self.assertTrue(RD.next_decision("", [])[0])
        self.assertTrue(RD.next_decision("on", [])[0])

    def test_round_start_decision_obeys_the_switch_for_chain_and_backstop(self):
        # vars are fixed when a run is created, so the round checks the switch itself at its start (FT-1255)
        self.assertEqual(RD.round_decision("off", "chain"), (False, "skipped: kill switch"))
        self.assertEqual(RD.round_decision(" OFF ", "backstop"), (False, "skipped: kill switch"))
        self.assertTrue(RD.round_decision("off", "manual")[0])
        self.assertTrue(RD.round_decision("", "chain")[0])
        self.assertTrue(RD.round_decision("on", "chain")[0])
        self.assertTrue(RD.round_decision("on", "backstop")[0])

    def test_a_skipped_round_writes_a_note_and_no_jobs(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": "", "GITHUB_OUTPUT": ""}):
            self.assertEqual(RD.skip_round(d, "chain", "skipped: kill switch"), 0)
            note = json.loads((Path(d) / "round.json").read_text(encoding="utf-8"))
        self.assertEqual(note["skipped"], "skipped: kill switch")
        self.assertEqual(note["jobs"], {})
        self.assertEqual(note["trigger"], "chain")

    def test_skip_writes_skipped_true_to_github_output_as_the_digest_condition_reads_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            out_file = Path(d) / "github_output"
            with unittest.mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(out_file), "GITHUB_STEP_SUMMARY": ""}):
                RD.skip_round(str(Path(d) / "round-out"), "backstop", "skipped: kill switch")
            lines = out_file.read_text(encoding="utf-8").splitlines()
        # forge-round.yml: round job `outputs.skipped: steps.run.outputs.skipped`; digest runs unless it is 'true'
        self.assertIn("skipped=true", lines)

    def test_prev_round_skips_a_skipped_note_and_returns_the_older_real_one(self):
        import json
        import tempfile
        real = {"round_id": "r-real", "flynnos_sha": "a" * 40, "fail_streak": 2}
        skipped = {"skipped": "skipped: kill switch", "jobs": {}, "fail_streak": 0}
        notes = {"30": skipped, "20": real, "10": {"round_id": "r-older"}}
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict(os.environ, {"RUNNER_TEMP": d}):
            gh = RD.Gh("owner/repo")
            gh.list_runs = lambda **kw: [{"databaseId": int(i)} for i in notes]

            def fake_gh(args, check=True):
                dest = Path(args[args.index("-D") + 1])
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "round.json").write_text(json.dumps(notes[args[2]]), encoding="utf-8")
                return ""
            gh._gh = fake_gh
            self.assertEqual(gh.prev_round(), real)
            self.assertEqual(gh.prev_round("20"), {"round_id": "r-older"})

    def test_no_double_dispatch(self):
        self.assertFalse(RD.next_decision("", [{"databaseId": 7}])[0])

    def test_backstop(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        old = {"status": "completed", "createdAt": "2026-12-20T07:00:00Z"}
        new = {"status": "completed", "createdAt": "2026-12-20T10:30:00Z"}
        live = {"status": "in_progress", "createdAt": "2026-12-20T01:00:00Z"}
        self.assertTrue(RD.backstop_decision("", [old], now)[0])
        self.assertTrue(RD.backstop_decision("", [], now)[0])
        self.assertFalse(RD.backstop_decision("", [new, old], now)[0])
        self.assertFalse(RD.backstop_decision("", [live], now)[0])
        self.assertFalse(RD.backstop_decision("off", [old], now)[0])

    def test_backoff_grows_after_failed_rounds_and_caps(self):
        self.assertEqual([RD.gap_minutes(n) for n in range(6)], [10, 20, 40, 180, 180, 180])

    def test_a_round_fails_only_when_every_job_it_started_failed(self):
        bad = {"state": "ran", "conclusion": "failure"}
        ok = {"state": "ran", "conclusion": "success"}
        skip = {"state": "skipped_fixed", "conclusion": "skipped"}
        self.assertTrue(RD.round_failed({"a": bad, "b": {"state": "never_started", "conclusion": "never_started"}, "c": skip}))
        self.assertFalse(RD.round_failed({"a": bad, "b": ok}))
        self.assertFalse(RD.round_failed({"c": skip}))
        self.assertFalse(RD.round_failed({}))

    def test_the_summary_says_how_to_resume_when_the_switch_is_off(self):
        note = {"round_id": "r1", "flynnos_sha": SHA, "trigger": "manual", "seed": 1, "minutes": 5, "jobs": {}, "switch": "off"}
        self.assertIn("delete the repository variable", RD.render_md(note))
        note["switch"] = ""
        self.assertNotIn("FORGE_CONTINUOUS", RD.render_md(note))

    def test_median(self):
        self.assertEqual(RD.median_minutes([{"minutes": 30}, {"minutes": 50}, {"minutes": 40}]), 40)
        self.assertIsNone(RD.median_minutes([]))


if __name__ == "__main__":
    unittest.main()
