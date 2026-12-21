"""Self-check for the Tentacle scorer (synthetic data only).

Builds small fake bundles (truth.json, tentacle.jsonl, tentacle-status.json) and a fake
flynnos checkout, and checks each outcome: caught, wrong playbook, missed, quiet, false
alarm, gap, not run, a plan with the wrong target, a bad playbook name, and the table.

    python3 -m unittest discover -s forge/tests -t .
"""
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge import lab_score as L  # noqa: E402

T0 = 1_797_000_000_000          # the injection, unix ms


def iso(ms):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def would_have(playbook, at, actions, ready=True):
    return {"kind": "would_have", "would_have": {
        "playbook": playbook, "mode": "warn", "at_ms": at, "trigger": {"time_ms": at, "message": "x"},
        "actions": [{"verb": v, "args": a} for v, a in actions],
        "preconditions": [{"check": "c", "outcome": "passed" if ready else "failed"}], "blocked": []}}


def event(at, message, source="kmsg"):
    return {"kind": "event", "event": {"time_ms": at, "source": source, "message": message}}


def make_bundle(root, sid, expected="oom_kill", plan=None, wanted=None, lines=(), status="started", alive=True,
                result="ok", target="runner", detections=None, collector="tentacle", truth_extra=None, exited=None):
    b = Path(root) / sid
    (b / "extra").mkdir(parents=True)
    truth = {"schema": 1, "scenario_id": sid, "category": "memory", "target": target,
             "inject_start_utc": iso(T0), "inject_end_utc": iso(T0 + 30_000), "repair_end_utc": iso(T0 + 35_000),
             "expected_detections": detections or [{"source": "kernel", "template_hint": "Out of memory"}],
             "expected_playbook": expected, "expected_playbook_wanted": wanted, "expected_plan": plan,
             "result": {"status": result, "error": ""}}
    truth.update(truth_extra or {})
    (b / "truth.json").write_text(json.dumps(truth))
    (b / "meta.json").write_text(json.dumps({"bundle_schema": 1, "collector": collector}))
    if status:
        doc = {"state": status, "version": "tentacle 0.3.99", "alive_at_stop": alive}
        if exited is not None:
            doc["exited_cleanly"] = exited
        if status == "cannot_run":
            doc["error"] = "exec format error"
        (b / "extra" / "tentacle-status.json").write_text(json.dumps(doc))
    if lines is not None:
        (b / "tentacle.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    return b


class Scoring(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def score(self, sid, **kw):
        playbooks = kw.pop("playbooks", {"names": ["oom_kill", "restart_loop", "unit_failed"]})
        return L.score_bundle(make_bundle(self.dir, sid, **kw), playbooks, "a" * 40, "main")

    def test_caught_with_exact_plan(self):
        s = self.score("caught", plan=["record:oom_kill"], lines=[
            event(T0 + 1000, "Out of memory: Killed process 1"), would_have("oom_kill", T0 + 2000, [("record", ["oom_kill"])])])
        self.assertEqual(s["outcome"], "caught")
        self.assertTrue(s["plan_exact"])
        self.assertEqual(s["time_to_detect_s"], 2.0)
        self.assertEqual(s["hints"], {"of": 1, "seen": 1, "unseen": []})

    def test_caught_but_wrong_target_fails_the_plan(self):
        # The Forge's reason to exist: a restart of 'memory' must fail.
        s = self.score("wrongtarget", expected="unit_failed", plan=["reset_failed_unit:pg-oom", "restart_unit:pg-oom"],
                       lines=[would_have("unit_failed", T0 + 500, [("reset_failed_unit", ["pg-oom"]), ("restart_unit", ["memory"])])])
        self.assertEqual(s["outcome"], "caught")
        self.assertFalse(s["plan_exact"])
        self.assertEqual(s["plan_got"], ["reset_failed_unit:pg-oom", "restart_unit:memory"])

    def test_wildcard_matches_one_argument_only(self):
        self.assertTrue(L.plan_matches(["mount:*"], ["mount:/mnt/a"]))
        self.assertFalse(L.plan_matches(["mount:*"], ["mount:/mnt/a:b"]))
        self.assertFalse(L.plan_matches(["mount:*"], ["umount:/mnt/a"]))
        self.assertFalse(L.plan_matches(["record:a"], ["record:a", "verify:b"]))
        self.assertFalse(L.plan_matches(["restart_unit:pg-a"], ["restart_unit:memory"]))

    def test_a_named_placeholder_must_be_the_same_value_everywhere(self):
        want = ["mount:@m", "verify:mount_present:@m"]
        self.assertTrue(L.plan_matches(want, ["mount:/mnt/a", "verify:mount_present:/mnt/a"]))
        self.assertFalse(L.plan_matches(want, ["mount:/mnt/a", "verify:mount_present:/mnt/b"]))

    def test_wrong_playbook_missed_and_new_template_is_not_a_detection(self):
        s = self.score("wrong", lines=[would_have("restart_loop", T0 + 1000, [("record", ["restart_loop"])])])
        self.assertEqual(s["outcome"], "wrong_playbook")
        self.assertEqual(s["extra_playbooks"], {"restart_loop": 1})
        s = self.score("missed", lines=[would_have("new_template", T0 + 1000, [("record", ["new_template"])]),
                                        event(T0 + 500, "Out of memory: Killed process 1")])
        self.assertEqual(s["outcome"], "missed")        # the Tentacle saw the line and Kora planned nothing
        self.assertEqual(s["novel_in_window"], 1)
        s = self.score("unseen", lines=[would_have("new_template", T0 + 1000, [("record", ["new_template"])])])
        self.assertEqual(s["outcome"], "unseen")        # not one expected line reached the Tentacle
        self.assertEqual(s["hints"]["unseen"], ["Out of memory"])

    def test_window_edges(self):
        late = T0 + 35_000 + L.GRACE_MS
        self.assertEqual(self.score("on_edge", lines=[would_have("oom_kill", late, [("record", ["oom_kill"])])])["outcome"], "caught")
        s = self.score("past_edge", lines=[event(T0 + 5, "Out of memory"), would_have("oom_kill", late + 1, [("record", ["oom_kill"])])])
        self.assertEqual(s["outcome"], "missed")
        self.assertEqual(s["plans_after_window"], 1)

    def test_a_plan_before_the_injection_is_a_start_up_plan_not_a_false_alarm(self):
        s = self.score("early", lines=[would_have("restart_loop", T0 - 5000, [("record", ["restart_loop"])]),
                                      would_have("oom_kill", T0 + 1000, [("record", ["oom_kill"])])])
        self.assertEqual(s["outcome"], "caught")
        self.assertEqual(s["false_alarms"], 0)
        self.assertEqual(s["startup_plans"], 1)
        self.assertEqual(s["startup_playbooks"], {"restart_loop": 1})

    def test_none_scenarios_count_only_plans_from_the_injection_on(self):
        s = self.score("quiet", expected="none", lines=[event(T0, "hello")])
        self.assertEqual(s["outcome"], "quiet")
        # A start-up plan, before anything was done to the machine, does not make a quiet run noisy.
        s = self.score("startup", expected="none", lines=[would_have("unit_failed", T0 - 9000, [("restart_unit", ["x"])])])
        self.assertEqual(s["outcome"], "quiet")
        self.assertEqual(s["startup_plans"], 1)
        self.assertEqual(s["false_alarms"], 0)
        s = self.score("noisy", expected="none", lines=[would_have("unit_failed", T0 + 9000, [("restart_unit", ["x"])])])
        self.assertEqual(s["outcome"], "false_alarm")
        self.assertEqual(s["false_alarms"], 1)

    def test_blind_when_no_collector_reads_what_the_fault_writes(self):
        file_only = [{"source": "file", "template_hint": "disk is full"}]
        self.assertEqual(self.score("blindfile", detections=file_only, lines=[])["outcome"], "blind")
        s = self.score("blindgap", expected="gap", wanted="disk_full", detections=file_only, lines=[])
        self.assertEqual(s["outcome"], "blind")
        # The start line lists what really ran: docker was not switched on, so a docker fault is invisible.
        b = make_bundle(self.dir, "blinddocker", detections=[{"source": "docker", "template_hint": "container die"}], lines=[])
        (b / "extra" / "tentacle.err").write_text("tentacle: started: device pg, warn mode, collectors kmsg,journal,metrics, quiet: x\n")
        s = L.score_bundle(b, {"names": ["oom_kill"]})
        self.assertEqual(s["outcome"], "blind")
        self.assertEqual(s["sources"]["no_collector"], ["docker"])
        # The same fault with docker started is a miss.
        b = make_bundle(self.dir, "sawdocker", detections=[{"source": "docker", "template_hint": "container die"}], lines=[])
        (b / "extra" / "tentacle.err").write_text("tentacle: started: device pg, warn mode, collectors kmsg,journal,docker, quiet: x\n")
        self.assertEqual(L.score_bundle(b, {"names": ["oom_kill"]})["outcome"], "unseen")

    def test_a_fault_the_tentacle_saw_under_another_source_is_not_blind(self):
        ev = {"kind": "event", "event": {"time_ms": T0 + 5, "source": "journal", "message": "disk is full"}}
        s = self.score("sawit", detections=[{"source": "file", "template_hint": "disk is full"}], lines=[ev])
        self.assertEqual(s["outcome"], "missed")

    def test_a_caught_fault_is_never_blind(self):
        s = self.score("c", detections=[{"source": "file", "template_hint": "x"}],
                       lines=[would_have("oom_kill", T0 + 1, [("record", ["oom_kill"])])])
        self.assertEqual(s["outcome"], "caught")

    def test_hints_are_found_with_the_unit_or_tag_in_front(self):
        ev = {"kind": "event", "event": {"time_ms": T0 + 10, "source": "journal", "unit": "pg-oom.service",
                                          "message": "Main process exited", "fields": {"identifier": "pg-app"}}}
        s = self.score("hint", detections=[{"source": "journal", "template_hint": "pg-oom.service: Main process exited"},
                                           {"source": "journal", "template_hint": "pg-app: Main process exited"},
                                           {"source": "journal", "template_hint": "not there"}], lines=[ev])
        self.assertEqual(s["hints"]["seen"], 2)
        self.assertEqual(s["hints"]["unseen"], ["not there"])

    def test_a_plan_about_the_right_thing_from_another_playbook_is_not_caught(self):
        extra = {"expected_related": ["unit_failed"], "expected_related_target": "pg-crashloop"}
        got = would_have("unit_failed", T0 + 500, [("restart_unit", ["pg-crashloop.service"])])
        s = self.score("wrongfix", expected="restart_loop", plan=["record:restart_loop"], truth_extra=extra, lines=[got],
                       playbooks={"names": ["restart_loop", "unit_failed"]})
        self.assertEqual(s["outcome"], "noticed_wrong_fix")
        other = would_have("unit_failed", T0 + 500, [("restart_unit", ["something-else.service"])])
        s = self.score("otherunit", expected="restart_loop", truth_extra=extra, lines=[other],
                       playbooks={"names": ["restart_loop", "unit_failed"]})
        self.assertEqual(s["outcome"], "wrong_playbook")

    def test_runner_noise_is_counted_apart_and_never_scored(self):
        noisy = would_have("unit_failed", T0 + 500, [("restart_unit", ["x"])])
        noisy["would_have"]["trigger"]["unit"] = "systemd-fsck@dev-disk-cloud-resource\\x2dpart1.service"
        b = make_bundle(self.dir, "noise", expected="gap", wanted="disk_full", lines=[noisy])
        s = L.score_bundle(b, {"names": ["oom_kill"]}, noise={"systemd-fsck@dev-disk-cloud-resource\\x2dpart1.service"})
        self.assertEqual(s["outcome"], "gap_silent")
        self.assertEqual(s["runner_noise_plans"], 1)
        s = L.score_bundle(b, {"names": ["oom_kill"]}, noise=set())
        self.assertEqual(s["outcome"], "gap_noticed")
        self.assertTrue(L.load_noise())     # the real list is not empty

    def test_a_tentacle_that_had_to_be_killed_counts_as_died(self):
        s = self.score("killed", lines=[event(T0, "x")], exited=False)
        self.assertEqual(s["outcome"], "tentacle_died")

    def test_untestable_and_triage_are_carried(self):
        s = self.score("untest", truth_extra={"expected_untestable": "reboots"}, lines=[])
        self.assertEqual(s["outcome"], "not_testable")
        s = self.score("tri", truth_extra={"expected_triage": {"side": "playbook", "note": "wants app"}}, lines=[event(T0 + 5, "Out of memory")])
        self.assertEqual(s["outcome"], "missed")
        self.assertEqual(s["triage"], {"side": "playbook", "note": "wants app"})

    def test_masked_when_the_warm_up_already_used_the_playbook(self):
        s = self.score("masked", lines=[would_have("oom_kill", T0 - 8000, [("record", ["oom_kill"])])])
        self.assertEqual(s["outcome"], "masked")

    def test_a_tentacle_that_died_is_not_a_fair_miss_or_a_quiet_run(self):
        self.assertEqual(self.score("died", lines=[event(T0, "x")], alive=False)["outcome"], "tentacle_died")
        self.assertEqual(self.score("diednone", expected="none", lines=[event(T0, "x")], alive=False)["outcome"], "tentacle_died")
        # What it did catch before it died still counts.
        s = self.score("diedcaught", lines=[would_have("oom_kill", T0 + 1, [("record", ["oom_kill"])])], alive=False)
        self.assertEqual(s["outcome"], "caught")

    def test_the_run_error_text_is_not_copied_into_the_score(self):
        b = make_bundle(self.dir, "err", result="inject_failed", lines=[])
        t = json.loads((b / "truth.json").read_text())
        t["result"]["error"] = "password=hunter2 raw output"
        (b / "truth.json").write_text(json.dumps(t))
        s = L.score_bundle(b, {"names": ["oom_kill"]})
        self.assertEqual(s["outcome"], "invalid_run")
        self.assertNotIn("hunter2", json.dumps(s))
        self.assertNotIn("run_error", s)

    def test_record_only_exact_plans_are_marked(self):
        s = self.score("rec", plan=["record:oom_kill"], lines=[would_have("oom_kill", T0 + 1, [("record", ["oom_kill"])])])
        self.assertTrue(s["plan_record_only"])
        s = self.score("act", expected="unit_failed", plan=["restart_unit:x"], lines=[would_have("unit_failed", T0 + 1, [("restart_unit", ["x"])])])
        self.assertTrue(s["plan_exact"])
        self.assertFalse(s["plan_record_only"])

    def test_gap_is_neither_caught_nor_missed(self):
        s = self.score("gap1", expected="gap", wanted="disk_full", lines=[would_have("restart_loop", T0 + 1, [("record", ["restart_loop"])])])
        self.assertEqual(s["outcome"], "gap_noticed")
        self.assertEqual(s["noticed_playbooks"], {"restart_loop": 1})
        self.assertEqual(self.score("gap2", expected="gap", wanted="disk_full", lines=[])["outcome"], "gap_silent")

    def test_not_run_always_says_why(self):
        s = self.score("cannot", status="cannot_run", lines=None)
        self.assertEqual(s["outcome"], "not_run")
        self.assertIn("could not run", s["reason"])
        self.assertNotIn("exec format error", json.dumps(s))
        s = self.score("haos", status=None, lines=None, target="haos", collector="stub")
        self.assertEqual(s["outcome"], "not_run")
        self.assertIn("haos", s["reason"])
        s = self.score("nohook", status=None, lines=None, collector="stub")
        self.assertEqual(s["outcome"], "not_run")
        self.assertTrue(s["reason"])
        s = self.score("dead", lines=[], alive=False)
        self.assertEqual(s["outcome"], "tentacle_failed")

    def test_a_bad_name_is_not_scored_as_a_miss(self):
        s = self.score("badname", expected="unit_crash_loop", lines=[])
        self.assertEqual(s["outcome"], "bad_name")

    def test_failed_runs_are_not_scored(self):
        self.assertEqual(self.score("inj", result="inject_failed", lines=[])["outcome"], "invalid_run")
        s = self.score("timelimit", result="time_limit", lines=[event(T0 + 5, "Out of memory")])
        self.assertEqual(s["outcome"], "missed")
        self.assertTrue(s["careful"])

    def test_unreadable_lines_are_counted(self):
        b = make_bundle(self.dir, "junk", lines=[])
        (b / "tentacle.jsonl").write_text("not json\n" + json.dumps(would_have("oom_kill", T0 + 1, [("record", ["oom_kill"])])) + "\n")
        s = L.score_bundle(b, {"names": ["oom_kill"]})
        self.assertEqual(s["outcome"], "caught")
        self.assertEqual(s["tentacle"]["unreadable_lines"], 1)

    def test_a_plan_that_would_not_act_is_still_caught_but_not_ready(self):
        s = self.score("notready", lines=[would_have("oom_kill", T0 + 1, [("record", ["oom_kill"])], ready=False)])
        self.assertEqual(s["outcome"], "caught")
        self.assertFalse(s["plan_ready"])


class Table(unittest.TestCase):
    def test_table_counts(self):
        def s(sid, outcome, exp, **kw):
            d = {"format": L.SCORE_FORMAT, "scenario_id": sid, "outcome": outcome, "expected": {"playbook": exp, "wanted_playbook": kw.pop("wanted", None)}}
            d.update(kw)
            return d
        scores = [s("a", "caught", "oom_kill", plan_exact=True, time_to_detect_s=4.0, plan_ready=True, false_alarms=1),
                  s("b", "caught", "oom_kill", plan_exact=False, time_to_detect_s=8.0, plan_ready=False),
                  s("c", "missed", "oom_kill"),
                  s("d", "wrong_playbook", "restart_loop", extra_plans=2),
                  s("e", "quiet", "none"), s("f", "false_alarm", "none", false_alarms=3),
                  s("g", "gap_noticed", "gap", wanted="disk_full", noticed_playbooks={"restart_loop": 1}),
                  s("h", "gap_silent", "gap", wanted="fan_failure"),
                  s("i", "not_run", "oom_kill", reason="haos"), s("j", "not_run", "none", reason="haos")]
        t = L.aggregate(scores, {})
        tot = t["totals"]
        self.assertEqual((tot["runs"], tot["caught"], tot["missed"], tot["wrong_playbook"]), (4, 2, 1, 1))
        self.assertEqual((tot["plan_checked"], tot["plan_exact"]), (2, 1))
        self.assertEqual((tot["quiet_runs"], tot["false_alarm_runs"], tot["gap_scenarios"], tot["gap_noticed"]), (1, 1, 2, 1))
        self.assertEqual(tot["not_scored"], 2)
        by = {r["playbook"]: r for r in t["by_playbook"]}
        self.assertEqual(by["oom_kill"]["runs"], 3)
        self.assertEqual(by["oom_kill"]["not_scored"], 1)
        self.assertEqual(by["oom_kill"]["false_alarm_plans"], 0)
        self.assertEqual(tot["not_run"], 2)
        self.assertEqual(tot["startup_plans"], 0)
        self.assertEqual(by["none"]["false_alarm_plans"], 3)
        md = L.render_md(t)
        self.assertIn("`oom_kill`", md)
        self.assertIn("`disk_full`", md)
        self.assertIn("haos", md)

    def test_a_planned_scenario_with_no_score_is_no_score(self):
        def s(sid):
            return {"format": L.SCORE_FORMAT, "scenario_id": sid, "outcome": "caught", "expected": {"playbook": "oom_kill"}, "plan_exact": True}
        t = L.aggregate([s("a")], {}, planned=["a", "b", "c"])
        self.assertEqual(t["totals"]["no_score"], 2)
        self.assertEqual(t["totals"]["scenarios"], 3)
        self.assertEqual(t["totals"]["not_scored"], 2)
        self.assertEqual(sorted(sum((n["scenarios"] for n in t["not_scored"] if n["outcome"] == "no_score"), [])), ["b", "c"])
        self.assertIn("no_score", L.render_md(t))

    def test_unseen_and_wrong_fix_have_their_own_counts_and_triage_is_listed(self):
        def s(sid, o, **kw):
            d = {"format": L.SCORE_FORMAT, "scenario_id": sid, "outcome": o, "expected": {"playbook": "oom_kill"}, "runner_noise_plans": 2}
            d.update(kw)
            return d
        t = L.aggregate([s("a", "unseen"), s("b", "noticed_wrong_fix", triage={"side": "playbook", "note": "n"}), s("c", "missed")], {})
        tot = t["totals"]
        self.assertEqual((tot["unseen"], tot["noticed_wrong_fix"], tot["missed"], tot["caught"], tot["runner_noise_plans"]), (1, 1, 1, 0, 6))
        self.assertEqual([x["scenario"] for x in t["triage"]], ["b"])
        md = L.render_md(t)
        self.assertIn("noticed with the wrong fix 1", md)
        self.assertIn("unseen 1", md)

    def test_blind_masked_and_died_are_apart_from_missed(self):
        def s(sid, o):
            return {"format": L.SCORE_FORMAT, "scenario_id": sid, "outcome": o, "expected": {"playbook": "oom_kill"}, "reason": "r"}
        t = L.aggregate([s("a", "blind"), s("b", "masked"), s("c", "tentacle_died"), s("d", "missed")], {})
        tot = t["totals"]
        self.assertEqual((tot["missed"], tot["blind"], tot["masked"], tot["tentacle_died"], tot["runs"]), (1, 1, 1, 1, 1))

    def test_ready_and_record_only_columns(self):
        def s(sid, **kw):
            d = {"format": L.SCORE_FORMAT, "scenario_id": sid, "outcome": "caught", "expected": {"playbook": "oom_kill"}, "plan_exact": True}
            d.update(kw)
            return d
        t = L.aggregate([s("a", plan_ready=True, plan_record_only=True), s("b", plan_ready=False, plan_record_only=False)], {})
        self.assertEqual((t["totals"]["no_confirm_check"], t["totals"]["record_only"], t["totals"]["plan_exact"]), (1, 1, 2))
        md = L.render_md(t)
        self.assertIn("record-only", md)
        self.assertIn("ready: not tested", md)
        self.assertNotIn("ready to act", md)


class Names(unittest.TestCase):
    def make_src(self, root, embed):
        pb = Path(root) / "crates" / "kora-core" / "playbooks"
        pb.mkdir(parents=True)
        (pb / "oom_kill.toml").write_text('[playbook.oom_kill]\nremedy = ["record:oom_kill"]\nmode = "warn"\n')
        (pb / "stray.toml").write_text('[playbook.stray]\nremedy = ["record:stray"]\n')
        src = Path(root) / "crates" / "kora-core" / "src"
        src.mkdir(parents=True)
        (src / "pack.rs").write_text("".join(f'("{n}", include_str!("../playbooks/{n}")),\n' for n in embed))

    def make_scen(self, root, rows):
        d = Path(root) / "scenarios"
        d.mkdir()
        for sid, body in rows.items():
            (d / f"{sid}.toml").write_text(f'id = "{sid}"\n[expected]\n{body}\n')
        return d

    def test_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_src(tmp, ["oom_kill.toml"])
            real = L.real_playbooks(tmp)
            self.assertEqual(sorted(real), ["oom_kill"])      # the stray file is not embedded, so not a playbook
            d = self.make_scen(tmp, {
                "ok": 'playbook = "oom_kill"', "none": 'playbook = "none"',
                "gap": 'playbook = "gap"\nwanted_playbook = "disk_full"',
                "closed": 'playbook = "gap"\nwanted_playbook = "oom_kill"',
                "bad": 'playbook = "unit_crash_loop"', "stray": 'playbook = "stray"'})
            errors, summary = L.check_names(real, d)
            self.assertEqual(summary["real"], 1)
            self.assertEqual(summary["missing"], 2)
            self.assertEqual(len(errors), 3)
            self.assertTrue(any("bad: expected playbook 'unit_crash_loop' does not exist" in e for e in errors))
            self.assertTrue(any("closed: marked as a gap" in e for e in errors))

    def test_a_pack_that_lists_a_missing_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_src(tmp, ["oom_kill.toml", "gone.toml"])
            with self.assertRaises(ValueError):
                L.real_playbooks(tmp)

    def test_the_catalogue_in_this_repo_is_well_formed(self):
        for path in sorted((ROOT / "scenarios").glob("*.toml")):
            exp = tomllib.loads(path.read_text())["expected"]
            if exp["playbook"] == "gap":
                self.assertTrue(exp.get("wanted_playbook"), path.name)
                self.assertNotIn("plan", exp, path.name)
            elif exp["playbook"] != "none":
                self.assertTrue(exp.get("plan"), f"{path.name}: a real playbook needs an expected plan")


if __name__ == "__main__":
    unittest.main()
