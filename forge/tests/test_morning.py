"""Self-check for the Forge morning note and the flynnos ref picker (synthetic data only).

Two nights of fake results go through the builder; the JSON, the change values and
the finding keys are checked.

    python3 -m unittest discover -s forge/tests -t .
"""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge import flynnos_ref as R  # noqa: E402
from forge import morning as M  # noqa: E402

SHA1 = "1" * 40
SHA2 = "2" * 40


def scrub(in_leaks, sigs):
    board = {"all": {"in_scope": {"cases": 100, "leaks": in_leaks}, "out_of_scope": {"cases": 20, "leaks": 5}}}
    leaks = {"leaks": [{"signature": s, "in_scope": ins, "leaks": 3, "cases": 10} for s, ins in sigs]}
    return {"scoreboard.json": board, "leaks.json": leaks}


def dialect(overall, misses):
    pbs = {"disk_io": {"n": 10, "hit": 10 - misses, "weakest": "locale (1/2)"}, "oom": {"n": 5, "hit": 5}}
    return {"scores.json": {"overall": overall, "stats": {"scored": 15}, "playbooks": pbs}}


def explain(passed):
    return {"board.json": {"models": {"m1": {"n": 10, "pass": passed}}}}


def mutants(killed, survivors, shift=0):
    # the key has no line; "where" does, and shift moves every survivor down the file
    rows = [{"task": f"t{i}", "where": f"scrub.rs:{i + shift}", "key": f"scrub.rs::f{i}::BinaryOperator::replace == with !=",
             "result": "survives"} for i in survivors]
    return {"board.json": {"totals": {"tasks": 10, "killed_tasks": killed}, "rows": rows}}


def run(rid, sha, files, conclusion="success"):
    return {"run": {"id": rid, "status": "completed", "conclusion": conclusion},
            "files": files, "tested": {"flynnos_sha": sha, "result": conclusion}, "buildfail": None}


NIGHT1 = {
    "forge-scrub-redteam": run("101", SHA1, scrub(2, [("token+plain", True), ("jwt+b64", True), ("pem+wrap", False)])),
    "forge-dialect-fuzz": run("102", SHA1, dialect(0.90, 2)),
    "forge-explain-lab": run("103", SHA1, explain(9)),
    "forge-mutant-killers": run("104", SHA1, mutants(6, [1, 2])),
}
NIGHT2 = {
    "forge-scrub-redteam": run("201", SHA2, scrub(3, [("token+plain", True), ("jwt+b64", True), ("url+qs", True)])),
    "forge-dialect-fuzz": run("202", SHA2, dialect(0.95, 1)),
    "forge-explain-lab": run("203", SHA2, explain(6)),
    "forge-mutant-killers": run("204", SHA2, mutants(6, [1, 2])),
    "forge-repair-gym": {"run": {"id": "205", "status": "completed", "conclusion": "failure"}, "files": {},
                         "tested": None, "buildfail": {"result": "build_failed", "flynnos_sha": SHA2}},
}


SURV1 = "forge-mutant-killers:survivor:scrub.rs::f1::BinaryOperator::replace == with !="


class MorningTests(unittest.TestCase):
    def setUp(self):
        self.n1 = M.build("2026-12-18", NIGHT1, None)
        self.n2 = M.build("2026-12-19", NIGHT2, self.n1)
        self.j2 = {j["name"]: j for j in self.n2["jobs"]}

    def test_shape(self):
        n = self.n2
        self.assertEqual((n["v"], n["date"], n["flynnos_sha"]), (1, "2026-12-19", SHA2))
        self.assertEqual([j["name"] for j in n["jobs"]], list(M.JOBS))
        for j in n["jobs"]:
            self.assertTrue({"name", "conclusion", "score", "prev_score", "change", "run_id"} <= set(j))
        for f in n["finds"]:
            self.assertEqual(set(f), {"key", "job", "kind", "title", "detail", "run_id"})
            self.assertIn(f["kind"], M.KINDS)
        json.dumps(n)

    def test_first_night_is_new_and_keys_are_stable(self):
        self.assertEqual({j["change"] for j in self.n1["jobs"] if j["score"]}, {"new"})
        keys = {f["key"] for f in self.n1["finds"]}
        self.assertEqual(keys, {
            "forge-scrub-redteam:leak:token+plain", "forge-scrub-redteam:leak:jwt+b64",  # in scope only
            "forge-dialect-fuzz:miss:disk_io",
            "forge-mutant-killers:survivor:scrub.rs::f1::BinaryOperator::replace == with !=",
            "forge-mutant-killers:survivor:scrub.rs::f2::BinaryOperator::replace == with !="})

    def test_change_values(self):
        self.assertEqual(self.j2["forge-dialect-fuzz"]["change"], "better")
        self.assertEqual(self.j2["forge-scrub-redteam"]["change"], "worse")  # more leaks is worse
        self.assertEqual(self.j2["forge-explain-lab"]["change"], "worse")
        self.assertEqual(self.j2["forge-mutant-killers"]["change"], "same")
        self.assertEqual(self.j2["forge-repair-gym"]["change"], "missing")
        self.assertEqual(self.j2["forge-root-cause"]["change"], "missing")
        self.assertEqual(self.j2["forge-explain-lab"]["prev_score"]["pass_rate"], 0.9)
        self.assertEqual(self.j2["forge-explain-lab"]["score"]["pass_rate"], 0.6)

    def test_repeats_are_not_finds_again(self):
        keys = {f["key"] for f in self.n2["finds"]}
        self.assertNotIn("forge-scrub-redteam:leak:token+plain", keys)
        self.assertNotIn("forge-dialect-fuzz:miss:disk_io", keys)
        self.assertFalse(any(k.startswith("forge-mutant-killers:") for k in keys))
        self.assertIn("forge-scrub-redteam:leak:url+qs", keys)  # genuinely new

    def test_regression_and_build_failed(self):
        by = {f["key"]: f for f in self.n2["finds"]}
        self.assertEqual(by["forge-explain-lab:regression:pass_rate"]["kind"], "regression")
        self.assertEqual(by["forge-repair-gym:build_failed:build"]["kind"], "build_failed")
        self.assertEqual(by["forge-repair-gym:build_failed:build"]["run_id"], "205")

    def test_open_keys_remember_repeats_and_survive_a_silent_night(self):
        self.assertIn(SURV1, self.n2["open_keys"])
        n3 = M.build("2026-12-20", {}, self.n2)  # nothing reported at all
        self.assertTrue(set(self.n2["open_keys"]) <= set(n3["open_keys"]))
        self.assertEqual(n3["finds"], [])
        n4 = M.build("2026-12-21", NIGHT2, n3)  # the same problems are still not new
        self.assertEqual([f["key"] for f in n4["finds"]], [])

    def test_survivor_key_ignores_line_numbers(self):
        for k in self.n1["open_keys"]:
            if "survivor" in k:
                self.assertNotRegex(k, r"\.rs:\d")
        moved = {**NIGHT2, "forge-mutant-killers": run("404", SHA2, mutants(6, [1, 2], shift=40))}
        n3 = M.build("2026-12-20", moved, self.n2)
        self.assertEqual([f for f in n3["finds"] if f["job"] == "forge-mutant-killers"], [])
        self.assertIn(SURV1, n3["open_keys"])
        self.assertEqual(sum(k.startswith("forge-mutant-killers:survivor") for k in n3["open_keys"]), 2)
        # an older board without "key" falls back to the file, still with no line number
        old = mutants(6, [1])
        del old["board.json"]["rows"][0]["key"]
        n4 = M.build("2026-12-20", {"forge-mutant-killers": run("5", SHA2, old)}, None)
        self.assertEqual([f["key"] for f in n4["finds"]], ["forge-mutant-killers:survivor:scrub.rs"])

    def test_fixed_problem_can_return_as_new(self):
        n3 = M.build("2026-12-20", {**NIGHT2, "forge-mutant-killers": run("304", SHA2, mutants(8, []))}, self.n2)
        self.assertNotIn(SURV1, n3["open_keys"])
        n4 = M.build("2026-12-21", NIGHT2, n3)
        self.assertIn(SURV1, {f["key"] for f in n4["finds"]})

    def test_unreadable_board_and_failed_run(self):
        runs = {"forge-dialect-fuzz": run("1", SHA1, {"scores.json": {"nonsense": 1}}),
                "forge-root-cause": {"run": {"id": "2", "status": "completed", "conclusion": "failure"},
                                     "files": {}, "tested": None, "buildfail": None}}
        n = M.build("2026-12-19", runs, None)
        self.assertEqual({f["key"] for f in n["finds"]},
                         {"forge-dialect-fuzz:other:unreadable", "forge-root-cause:other:run-failed"})

    def test_markdown_and_files(self):
        md = M.render_md(self.n2)
        self.assertIn("flynnos tested", md)
        self.assertIn("forge-repair-gym", md)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "in" / "forge-dialect-fuzz"
            (d / "board").mkdir(parents=True)
            (d / "run.json").write_text(json.dumps({"id": 7, "status": "completed", "conclusion": "success"}))
            (d / "board" / "scores.json").write_text(json.dumps(dialect(0.8, 3)["scores.json"]))
            (d / "board" / "tested.json").write_text(json.dumps({"flynnos_sha": SHA1}))
            prev = Path(td) / "prev.json"
            prev.write_text(json.dumps(self.n1))
            self.assertEqual(M.main(["build", "--in", str(Path(td) / "in"), "--prev", str(prev),
                                     "--date", "2026-12-19", "--out", str(Path(td) / "out")]), 0)
            got = json.loads((Path(td) / "out" / "forge-morning.json").read_text())
            self.assertEqual(got["flynnos_sha"], SHA1)
            self.assertEqual({j["name"]: j["change"] for j in got["jobs"]}["forge-dialect-fuzz"], "worse")
            self.assertTrue((Path(td) / "out" / "forge-morning.md").is_file())


def classify(eval_=None, accepted=False):
    b = {"lines": 404, "test_lines": 113, "accepted": accepted}
    if eval_:
        b["eval"] = eval_
    return {"board.json": b}


def gym(best_by_case):
    return {"evidence.json": {"cases": {n: {"trusted": True, "best": b} for n, b in best_by_case.items()}}}


class NoDataTests(unittest.TestCase):
    """FT-1310, FT-1313: nothing scored is "no data", never a score of 0.0 and never a regression."""

    def night(self, date, sha, files, prev, job="forge-tiny-classifier"):
        return M.build(date, {job: run("1", sha, files)}, prev)

    def job(self, note, name):
        return {j["name"]: j for j in note["jobs"]}[name]

    def test_a_classifier_that_trained_nothing_has_no_accuracy_and_no_regression(self):
        n1 = self.night("2026-12-20", SHA1, classify({"n": 113, "correct": 30}), None)
        self.assertEqual(self.job(n1, "forge-tiny-classifier")["score"]["accuracy"], 0.2655)
        n2 = self.night("2026-12-21", SHA2, classify(None), n1)  # lesson was empty: no "eval" at all
        j = self.job(n2, "forge-tiny-classifier")
        self.assertNotIn("accuracy", j["score"])
        self.assertEqual(j["change"], "missing")
        self.assertFalse([f for f in n2["finds"] if f["kind"] == "regression"])
        self.assertIn("No data", M.render_md(n2))

    def test_a_real_zero_is_still_a_score(self):
        n1 = self.night("2026-12-20", SHA1, classify({"n": 113, "correct": 30}), None)
        n2 = self.night("2026-12-21", SHA2, classify({"n": 113, "correct": 0}), n1)
        self.assertEqual(self.job(n2, "forge-tiny-classifier")["score"]["accuracy"], 0.0)
        self.assertIn("forge-tiny-classifier:regression:accuracy", {f["key"] for f in n2["finds"]})

    def test_empty_inputs_give_no_rate(self):
        self.assertIsNone(M._rate(0, 0))
        self.assertEqual(M._rate(0, 3), 0.0)
        n = self.night("2026-12-21", SHA1, gym({}), None, "forge-repair-gym")  # no cases at all
        self.assertNotIn("fixed_rate", self.job(n, "forge-repair-gym")["score"])
        self.assertEqual(self.job(n, "forge-repair-gym")["change"], "missing")

    def test_same_flynnos_sha_is_model_noise_not_a_regression(self):
        n1 = self.night("2026-12-20", SHA1, gym({"a": ["s"], "b": None, "c": None}), None, "forge-repair-gym")
        self.assertEqual(self.job(n1, "forge-repair-gym")["score"]["fixed_rate"], 0.3333)
        n2 = self.night("2026-12-21", SHA1, gym({"a": None, "b": None, "c": None}), n1, "forge-repair-gym")
        j = self.job(n2, "forge-repair-gym")
        self.assertEqual((j["change"], j["score"]["fixed_rate"], j.get("flaky_metric")), ("worse", 0.0, True))
        self.assertFalse([f for f in n2["finds"] if f["kind"] == "regression"])
        # never dropped silently: filed once as a flaky metric, and named in the note
        flaky = [f for f in n2["finds"] if f["kind"] == "flaky_metric"]
        self.assertEqual([f["key"] for f in flaky], ["forge-repair-gym:flaky_metric:fixed_rate"])
        self.assertIn("Flaky metric", M.render_md(n2))
        n2b = self.night("2026-12-22", SHA1, gym({"a": None, "b": None, "c": None}), n2, "forge-repair-gym")
        self.assertFalse([f for f in n2b["finds"] if f["kind"] == "flaky_metric"])  # deduped: it is in open_keys
        n3 = self.night("2026-12-22", SHA2, gym({"a": None, "b": None, "c": None}), n1, "forge-repair-gym")
        self.assertIn("forge-repair-gym:regression:fixed_rate", {f["key"] for f in n3["finds"]})  # new code: reported


class ShardAndNoDataTests(unittest.TestCase):
    def test_a_baseline_timeout_shard_is_its_own_find_at_once(self):
        board = mutants(6, [])
        board["board.json"]["shard_problems"] = [{"shard": 14, "status": "baseline_timeout"}, {"shard": 3, "status": "failed"}]
        n = M.build("2026-12-21", {"forge-mutant-killers": run("1", SHA1, board)}, None)
        by = {f["key"]: f for f in n["finds"]}
        f = by["forge-mutant-killers:other:baseline-timeout-shard-14"]
        self.assertEqual(f["title"], "baseline timed out on shard 14")
        self.assertNotIn("forge-mutant-killers:build_failed:build", by)
        self.assertEqual(len([k for k in by if "baseline-timeout" in k]), 1)  # only baseline_timeout shards

    def test_a_succeeded_job_with_no_score_is_marked_no_data(self):
        n = M.build("2026-12-21", {"forge-tiny-classifier": run("1", SHA1, classify(None))}, None)
        j = {x["name"]: x for x in n["jobs"]}["forge-tiny-classifier"]
        self.assertTrue(j["no_data"])


class FlynnosRefTests(unittest.TestCase):
    PIN = "a" * 40
    HEAD = "b" * 40

    def remote(self, repo, ref):
        return {"refs/heads/main": self.HEAD, "refs/heads/topic": "c" * 40}.get(ref)

    def pick(self, event, ref=""):
        return R.resolve("owner/repo", self.PIN, event, ref, remote=self.remote)

    def test_schedule_tests_main(self):
        r = self.pick("schedule")
        self.assertEqual((r["commit"], r["source"]), (self.HEAD, "main"))

    def test_dispatch_keeps_the_pin(self):
        r = self.pick("workflow_dispatch")
        self.assertEqual((r["commit"], r["source"]), (self.PIN, "pin"))

    def test_ref_input_wins(self):
        self.assertEqual(self.pick("workflow_dispatch", "main")["commit"], self.HEAD)
        self.assertEqual(self.pick("schedule", "topic")["commit"], "c" * 40)
        self.assertEqual(self.pick("workflow_dispatch", "d" * 40)["commit"], "d" * 40)

    def test_bad_input_is_refused(self):
        for bad in ("nope", "a b", "x;rm", "../x"):
            with self.assertRaises(ValueError):
                self.pick("workflow_dispatch", bad)

    def test_stamp_and_build_failed(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "board.json").write_text(json.dumps({"run_id": "1"}))
            self.assertEqual(R.main(["stamp", "--dir", td, "--job", "forge-x", "--sha", self.HEAD,
                                     "--source", "main", "--result", "success"]), 0)
            self.assertEqual(json.loads((Path(td) / "board.json").read_text())["flynnos_sha"], self.HEAD)
            self.assertEqual(json.loads((Path(td) / "tested.json").read_text())["flynnos_sha"], self.HEAD)
            self.assertEqual(R.main(["build-failed", "--dir", td, "--job", "forge-x", "--sha", self.HEAD,
                                     "--source", "main"]), 0)
            self.assertEqual(json.loads((Path(td) / "build-failed.json").read_text())["result"], "build_failed")

    def test_resolve_with_and_without_a_rust_pin(self):
        with tempfile.TemporaryDirectory() as td:
            for pin, want in (({"repo": "owner/repo", "commit": self.PIN}, False),
                              ({"repo": "owner/repo", "commit": self.PIN, "rust": "1.90.0"}, True)):
                p = Path(td) / "pins.json"
                p.write_text(json.dumps({"flynnos": pin}))
                out = Path(td) / "out.txt"
                out.write_text("")
                with unittest.mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(out), "EVENT_NAME": "workflow_dispatch",
                                                             "IN_FLYNNOS_REF": "", "GITHUB_STEP_SUMMARY": ""}):
                    self.assertEqual(R.main(["resolve", "--pins", str(p), "--job", "forge-x"]), 0)
                text = out.read_text()
                self.assertIn(f"flynnos_commit={self.PIN}", text)
                self.assertEqual("rust=1.90.0" in text, want)


if __name__ == "__main__":
    unittest.main()
