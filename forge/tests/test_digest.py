"""Self-check for the Forge digest (synthetic data only).

Six hourly rounds go through the digest one by one, as in production: a find that stays,
a find seen once (flaky), a find that starts half way, a job that fails three rounds in a
row, and a find that leaves the 24-hour window.

    python3 -m unittest discover -s forge/tests -t .
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge import digest as D  # noqa: E402
from forge.tests import test_morning as TM  # noqa: E402

SHA = "1" * 40
SCRUB, DIALECT = "forge-scrub-redteam", "forge-dialect-fuzz"


def hour(day, h, m=0):
    return f"2026-12-{day:02d}T{h:02d}:{m:02d}:00Z"


def round_note(i, started, scrub_ok=True, dialect="success", minutes=40, sha=SHA):
    jobs = {SCRUB: {"kind": "random", "state": "ran", "conclusion": "success", "run_id": str(1000 + i), "minutes": 12.0}}
    if dialect:
        jobs[DIALECT] = {"kind": "random", "state": "ran", "conclusion": dialect, "run_id": str(2000 + i), "minutes": 9.0}
    jobs["forge-root-cause"] = {"kind": "fixed", "state": "skipped_fixed", "conclusion": "skipped", "run_id": None, "minutes": None}
    return {"v": 1, "round_id": f"r202612{started[8:10]}{started[11:13]}{started[14:16]}-1111111", "trigger": "chain", "flynnos_sha": sha,
            "kp_sha": "2" * 40, "seed": 7, "started": started, "minutes": minutes, "stale": False, "run_id": str(50 + i), "jobs": jobs}


def runs_for(i, note, sigs, dialect_files):
    out = {SCRUB: TM.run(str(1000 + i), SHA, TM.scrub(len(sigs), sigs))}
    if DIALECT in note["jobs"]:
        c = note["jobs"][DIALECT]["conclusion"]
        out[DIALECT] = TM.run(str(2000 + i), SHA, dialect_files if c == "success" else {}, c)
    return out


def sigs_for(i):
    s = [("token+plain", True)]
    if i == 1:
        s.append(("jwt+b64", True))      # once only
    if i >= 3:
        s.append(("url+qs", True))       # from round 3 on
    return s


class DigestTests(unittest.TestCase):
    def play(self, count=6):
        state = D.empty_state()
        digests, notes = [], []
        for i in range(count):
            note = round_note(i, hour(20, 10 + i), dialect="success" if i < 3 else "failure", minutes=30 + i * 5)
            notes.append(note)
            e = D.entry_from_round(note, runs_for(i, note, sigs_for(i), TM.dialect(0.9, 0)), state["last_score"])
            D.add_round(state, e)
            now = datetime(2026, 12, 20, 10 + i, 30, tzinfo=timezone.utc)
            digests.append(D.make_digest(state, [note["round_id"]], now))
        return state, digests, notes

    def test_counts_first_round_and_flaky(self):
        state, ds, notes = self.play()
        f = {x["key"]: x for x in ds[-1]["finds"]}
        tok = f[f"{SCRUB}:leak:token+plain"]
        self.assertEqual((tok["count"], tok["of"], tok["flaky"], tok["first_round"]), (6, 6, False, notes[0]["round_id"]))
        jwt = f[f"{SCRUB}:leak:jwt+b64"]
        self.assertEqual((jwt["count"], jwt["of"], jwt["flaky"], jwt["first_round"]), (1, 6, True, notes[1]["round_id"]))
        url = f[f"{SCRUB}:leak:url+qs"]
        self.assertEqual((url["count"], url["of"], url["flaky"], url["first_round"]), (3, 6, False, notes[3]["round_id"]))

    def test_a_find_seen_once_early_is_not_flaky_yet(self):
        # one round of three is too few rounds to call a find flaky
        state, ds, _ = self.play(3)
        jwt = {x["key"]: x for x in ds[-1]["finds"]}[f"{SCRUB}:leak:jwt+b64"]
        self.assertEqual((jwt["count"], jwt["of"], jwt["flaky"]), (1, 3, False))

    def test_a_new_find_in_the_latest_round_only_is_not_flaky(self):
        state = D.empty_state()
        for i in range(6):
            note = round_note(i, hour(20, 10 + i))
            sigs = [("token+plain", True)] + ([("fresh+one", True)] if i == 5 else [])
            D.add_round(state, D.entry_from_round(note, runs_for(i, note, sigs, TM.dialect(0.9, 0)), state["last_score"]))
            d = D.make_digest(state, [note["round_id"]], datetime(2026, 12, 20, 10 + i, 30, tzinfo=timezone.utc))
        fresh = {x["key"]: x for x in d["finds"]}[f"{SCRUB}:leak:fresh+one"]
        self.assertEqual((fresh["count"], fresh["of"], fresh["flaky"]), (1, 6, False))

    def test_three_failures_in_a_row_is_a_find_two_are_not(self):
        state, ds, _ = self.play()
        keys = {x["key"]: x for x in ds[-1]["finds"]}
        fail = keys[f"{DIALECT}:job_failing:streak"]
        self.assertEqual((fail["kind"], fail["count"]), ("job_failing", 3))
        self.assertNotIn(f"{DIALECT}:job_failing:streak", {x["key"] for x in ds[4]["finds"]})   # only 2 by round 4
        # one failed run is never a find on its own
        self.assertFalse([k for k in keys if k.endswith(":other:run-failed")])

    def test_three_failed_rounds_in_a_row_are_a_find(self):
        state = D.empty_state()
        for i in range(3):
            note = round_note(i, hour(20, 10 + i))
            note["fail_streak"] = i
            D.add_round(state, D.entry_from_round(note, runs_for(i, note, [], TM.dialect(0.9, 0)), state["last_score"]))
        keys = {f["key"] for f in D.summarize(state, [])[0]}
        self.assertNotIn("forge-round:job_failing:rounds", keys)
        note = round_note(3, hour(20, 13))
        note["fail_streak"] = 3
        D.add_round(state, D.entry_from_round(note, runs_for(3, note, [], TM.dialect(0.9, 0)), state["last_score"]))
        f = {x["key"]: x for x in D.summarize(state, [])[0]}["forge-round:job_failing:rounds"]
        self.assertEqual((f["kind"], f["count"]), ("job_failing", 3))

    def test_stats_and_failed_jobs(self):
        state, ds, _ = self.play()
        s = ds[-1]["stats"]
        self.assertEqual((s["rounds_today"], s["rounds_window"], s["failed_jobs"]), (6, 6, [DIALECT]))
        self.assertEqual(s["median_minutes"], 42.5)

    def test_a_find_leaves_the_window_and_is_gone(self):
        state, ds, notes = self.play()
        note = round_note(9, hour(21, 11, 30), minutes=30)
        e = D.entry_from_round(note, runs_for(9, note, [("token+plain", True)], TM.dialect(0.9, 0)), state["last_score"])
        D.add_round(state, e)
        d = D.make_digest(state, [note["round_id"]], datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
        self.assertIn(f"{SCRUB}:leak:jwt+b64", d["gone"])
        keys = {x["key"]: x for x in d["finds"]}
        self.assertNotIn(f"{SCRUB}:leak:jwt+b64", keys)
        # the first round stays what it was when the key first appeared, even after that round left the window
        self.assertEqual(keys[f"{SCRUB}:leak:token+plain"]["first_round"], notes[0]["round_id"])
        self.assertIn(f"{SCRUB}:leak:jwt+b64", [g["key"] for g in state["gone"]])

    def test_the_same_round_twice_is_one_round(self):
        state, ds, notes = self.play(2)
        e = D.entry_from_round(notes[1], runs_for(1, notes[1], sigs_for(1), TM.dialect(0.9, 0)), state["last_score"])
        D.add_round(state, e)
        self.assertEqual(len(state["history"]), 2)

    def test_the_digest_has_the_shape_the_importer_checks(self):
        _, ds, _ = self.play()
        d = ds[-1]
        self.assertEqual(d["v"], 2)
        self.assertRegex(d["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertTrue(all(isinstance(j["name"], str) and "change" in j and "score" in j and "prev_score" in j for j in d["jobs"]))
        for f in d["finds"]:
            self.assertRegex(f["key"], r"^[ -_a-~]{1,300}$")
            self.assertTrue(isinstance(f["count"], int) and isinstance(f["of"], int) and f["of"] >= f["count"])
            self.assertIsInstance(f["flaky"], bool)
        self.assertEqual(d["open_keys"], sorted({f["key"] for f in d["finds"]}))

    def test_text(self):
        state, ds, _ = self.play()
        md = D.render_md(ds[-1])
        self.assertIn("Seen in 6 of 6 rounds", md)
        self.assertIn("flaky", md)
        daily = D.render_daily(state, ds[-1], datetime(2026, 12, 20, 15, 30, tzinfo=timezone.utc))
        self.assertIn("Forge daily, 2026-12-20", daily)
        self.assertIn("median round 42.5 min", daily)
        self.assertIn("in_scope_leaks", daily)
        self.assertIn("Gone:", daily)


class NoDataBaselineTests(unittest.TestCase):
    """A round that scored nothing keeps the last real score as the baseline (FT-1310)."""

    def test_baseline_survives_a_no_data_round(self):
        state = D.empty_state()
        job = "forge-tiny-classifier"

        def add(i, started, files):
            note = round_note(i, started)
            note["jobs"] = {job: {"kind": "fixed", "state": "ran", "conclusion": "success", "run_id": str(i), "minutes": 5.0}}
            runs = {job: TM.run(str(i), SHA, files)}
            e = D.entry_from_round(note, runs, state["last_score"], state.get("last_sha"))
            D.add_round(state, e)
            return e

        add(1, hour(20, 1), TM.classify({"n": 113, "correct": 30}))
        e2 = add(2, hour(20, 2), TM.classify(None))
        self.assertNotIn("accuracy", e2["jobs"][job]["score"])
        self.assertEqual(e2["jobs"][job]["change"], "missing")
        self.assertEqual(state["last_score"][job]["accuracy"], 0.2655)
        e3 = add(3, hour(20, 3), TM.classify({"n": 113, "correct": 30}))
        self.assertEqual(e3["jobs"][job]["change"], "same")
        self.assertEqual(state["last_sha"][job], SHA)


class NoDataAndFlakyTests(unittest.TestCase):
    JOB = "forge-tiny-classifier"

    def add(self, state, i, files, sha=SHA, conclusion="success"):
        note = round_note(i, hour(20, 1 + i))
        note["jobs"] = {self.JOB: {"kind": "fixed", "state": "ran", "conclusion": conclusion, "run_id": str(i), "minutes": 5.0}}
        run = TM.run(str(i), sha, files, conclusion)
        D.add_round(state, D.entry_from_round(note, {self.JOB: run}, state["last_score"], state.get("last_sha")))

    def keys(self, state):
        return {f["key"]: f for f in D.summarize(state, [])[0]}

    def test_no_data_for_three_rounds_is_a_find_two_are_not(self):
        state = D.empty_state()
        self.add(state, 0, TM.classify({"n": 10, "correct": 3}))
        self.add(state, 1, TM.classify(None))
        self.add(state, 2, TM.classify(None))
        self.assertNotIn(f"{self.JOB}:no_data:streak", self.keys(state))
        self.add(state, 3, TM.classify(None))
        f = self.keys(state)[f"{self.JOB}:no_data:streak"]
        self.assertEqual((f["kind"], f["count"], f["title"]), ("no_data", 3, f"{self.JOB} has scored no data for 3 rounds"))
        d = D.make_digest(state, [], datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc))
        self.assertTrue({j["name"]: j for j in d["jobs"]}[self.JOB]["no_data"])
        self.assertIn("No data this round", D.render_md(d))
        self.add(state, 4, TM.classify({"n": 10, "correct": 3}))  # data again: the find goes
        self.assertNotIn(f"{self.JOB}:no_data:streak", self.keys(state))

    def test_a_failing_job_is_not_a_no_data_job(self):
        state = D.empty_state()
        for i in range(4):
            self.add(state, i, {}, conclusion="failure")
        self.assertNotIn(f"{self.JOB}:no_data:streak", self.keys(state))

    def test_a_metric_moving_both_ways_on_one_sha_is_flaky(self):
        state = D.empty_state()
        for i, c in enumerate([0, 50, 0, 50]):  # a hundred trials a round: 0 and 50 are far outside each other's interval
            self.add(state, i, TM.classify({"n": 100, "correct": c}))
        f = self.keys(state)[f"{self.JOB}:flaky_metric:accuracy"]
        self.assertEqual((f["kind"], f["flaky"], f["count"]), ("flaky_metric", True, 4))
        d = D.make_digest(state, [], datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc))
        self.assertTrue({j["name"]: j for j in d["jobs"]}[self.JOB]["flaky_metric"])
        self.assertIn("Flaky metric", D.render_md(d))
        self.assertFalse([k for k in self.keys(state) if ":regression:" in k])  # a drop on one sha is no regression

    def test_a_one_way_move_or_a_new_sha_is_not_flaky(self):
        state = D.empty_state()
        for i, c in enumerate([5, 3, 1]):
            self.add(state, i, TM.classify({"n": 10, "correct": c}))
        self.assertNotIn(f"{self.JOB}:flaky_metric:accuracy", self.keys(state))
        state = D.empty_state()
        for i, (c, sha) in enumerate([(5, "a" * 40), (1, "b" * 40), (5, "c" * 40)]):
            self.add(state, i, TM.classify({"n": 10, "correct": c}), sha)
        self.assertNotIn(f"{self.JOB}:flaky_metric:accuracy", self.keys(state))


if __name__ == "__main__":
    unittest.main()
