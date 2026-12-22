"""Self-check for the soak scorer (synthetic data only)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge import soak_score as S  # noqa: E402

T0 = 1_797_000_000_000


def iso(ms):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def minute(n):
    return T0 + n * 60_000


def plan(pb, at, message="", unit=None, actions=()):
    trig = {"time_ms": at, "message": message}
    if unit:
        trig["unit"] = unit
    return {"kind": "would_have", "would_have": {"playbook": pb, "mode": "warn", "at_ms": at, "trigger": trig,
                                                  "actions": [{"verb": v, "args": a} for v, a in actions], "preconditions": [], "blocked": []}}


def disk_event(at, mount):
    return {"kind": "event", "event": {"time_ms": at, "source": "metrics", "message": "disk sample " + mount,
                                        "fields": {"sample": "disk", "mount": mount, "used_pct": "50"}}}


def bundle(root, lines, works=(), minutes=130, stop_at=None):
    b = Path(root) / "b"
    (b / "extra").mkdir(parents=True)
    tl = [{"kind": "start", "name": "tentacle", "at_utc": iso(T0), "version": "tentacle 0.3.99", "minutes": minutes},
          {"kind": "phase", "name": "slowfill_start", "at_utc": iso(minute(10))}]
    for w in works:
        name, a, z = w[:3]
        tl += [{"kind": "work_start", "name": name, "at_utc": iso(minute(a))},
               dict({"kind": "work_end", "name": name, "at_utc": iso(minute(z))}, **(w[3] if len(w) > 3 else {}))]
    end = minutes if stop_at is None else stop_at
    tl += [{"kind": "stop", "name": "tentacle", "at_utc": iso(minute(end))}, {"kind": "end", "name": "soak", "at_utc": iso(minute(end))}]
    (b / "soak-timeline.jsonl").write_text("".join(json.dumps(x) + "\n" for x in tl))
    (b / "extra" / "tentacle.alive_at_stop").write_text("alive\n")
    (b / "extra" / "tentacle.exited_cleanly").write_text("true\n")
    (b / "tentacle.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    return b


class Soak(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_(self, lines, works=(), noise=None, raw=False, **kw):
        # a healthy run has a heartbeat and has sampled at least one soak disk; raw=True leaves the lines as given
        if not raw:
            lines = [{"kind": "heartbeat", "time_ms": minute(125)}] + list(lines)
            if not any((l.get("event") or {}).get("fields", {}).get("sample") == "disk" for l in lines):
                lines.append(disk_event(minute(20), S.SAW))
        return S.score(bundle(self.tmp.name, lines, works, **kw), "a" * 40, noise=noise or set())

    def test_quiet_with_both_disks_sampled(self):
        d = self.run_([disk_event(minute(20), S.SLOW), disk_event(minute(20), S.SAW)])
        self.assertEqual(d["quiet"]["outcome"], "quiet")
        self.assertEqual(d["sawtooth"]["outcome"], "quiet")
        self.assertEqual(d["slowfill"]["outcome"], "missed")

    def test_slow_fill_caught_and_sawtooth_false_alarm(self):
        d = self.run_([disk_event(minute(20), S.SLOW), disk_event(minute(20), S.SAW),
                       plan(S.TREND, minute(70), "disk /mnt/pg-slowfill is filling up", actions=[("record", ["disk_filling"])]),
                       plan(S.TREND, minute(80), "disk /mnt/pg-sawtooth is filling up")])
        self.assertEqual(d["slowfill"]["outcome"], "caught")
        self.assertEqual(d["slowfill"]["minutes_after_fill_start"], 60.0)
        self.assertEqual(d["sawtooth"]["outcome"], "false_alarm")
        self.assertEqual(d["quiet"]["outcome"], "quiet")     # trend plans about the two disks are not quiet-machine plans

    def test_unseen_when_the_disk_was_never_sampled(self):
        self.assertEqual(self.run_([disk_event(minute(20), S.SAW)])["slowfill"]["outcome"], "unseen")

    def test_empty_tentacle_file_is_invalid_not_quiet(self):
        d = self.run_([], raw=True)
        self.assertEqual(d["outcome"], "invalid_run")
        self.assertIn("no events", d["reason"])

    def test_zero_heartbeats_is_invalid(self):
        d = self.run_([disk_event(minute(125), S.SLOW)], raw=True)
        self.assertEqual(d["outcome"], "invalid_run")
        self.assertIn("heartbeats", d["reason"])

    def test_a_dead_or_killed_tentacle_is_invalid(self):
        for name, val in (("alive_at_stop", "dead"), ("exited_cleanly", "false")):
            with self.subTest(name):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                b = bundle(tmp.name, [{"kind": "heartbeat", "time_ms": minute(125)}, disk_event(minute(20), S.SLOW)])
                (b / "extra" / ("tentacle." + name)).write_text(val + "\n")
                d = S.score(b, "a" * 40, noise=set())
                self.assertEqual(d["outcome"], "invalid_run")
                self.assertIn("died or had to be killed", d["reason"])

    def test_the_state_files_missing_after_stop_is_invalid(self):
        for name in ("alive_at_stop", "exited_cleanly"):
            with self.subTest(name):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                b = bundle(tmp.name, [{"kind": "heartbeat", "time_ms": minute(125)}, disk_event(minute(125), S.SLOW)])
                (b / "extra" / ("tentacle." + name)).unlink()
                d = S.score(b, "a" * 40, noise=set())
                self.assertEqual(d["outcome"], "invalid_run")
                self.assertIn("no record of its state", d["reason"])

    def test_a_tentacle_that_goes_silent_mid_run_is_invalid(self):
        d = self.run_([{"kind": "heartbeat", "time_ms": minute(60)}, disk_event(minute(60), S.SLOW)], raw=True)   # last sign at 60 of 130
        self.assertEqual(d["outcome"], "invalid_run")
        self.assertIn("went silent", d["reason"])
        self.tmp.cleanup()
        self.tmp = tempfile.TemporaryDirectory()
        ok = self.run_([{"kind": "heartbeat", "time_ms": minute(125)}, disk_event(minute(60), S.SLOW)], raw=True)
        self.assertEqual(ok["outcome"], "scored")

    def test_sawtooth_is_unseen_when_only_the_slow_disk_was_sampled(self):
        d = self.run_([disk_event(minute(20), S.SLOW)])
        self.assertEqual(d["sawtooth"]["outcome"], "unseen")
        self.assertEqual(d["slowfill"]["outcome"], "missed")

    def test_a_short_run_is_invalid(self):
        d = self.run_([disk_event(minute(20), S.SLOW)], stop_at=100)   # 100 of 130 minutes
        self.assertEqual(d["outcome"], "invalid_run")
        self.assertIn("100.0 of 130", d["reason"])

    def test_neither_disk_sampled_is_invalid(self):
        d = self.run_([{"kind": "heartbeat"}, {"kind": "event", "event": {"time_ms": minute(5), "message": "x", "fields": {}}}], raw=True)
        self.assertEqual(d["outcome"], "invalid_run")
        self.assertIn("either soak disk", d["reason"])

    def test_a_piece_that_did_not_run_is_not_quiet(self):
        d = self.run_([], works=[("apt_install_remove", 45, 46, {"ran": False}), ("oneshot_job_finished", 60, 61)])
        names = {w["name"]: w["outcome"] for w in d["own_work"]}
        self.assertEqual(names, {"apt_install_remove": "not_run", "oneshot_job_finished": "quiet"})
        self.assertEqual(d["totals"]["own_work_not_run_pieces"], 1)
        self.assertIn("1 of 2 pieces quiet (1 not run)", S.render(d))

    def test_a_plan_inside_a_piece_of_work_is_that_pieces_false_alarm(self):
        d = self.run_([plan("unit_failed", minute(31), "x")], works=[("oneshot_job_finished", 30, 30.5), ("apt_install_remove", 45, 46)])
        names = {w["name"]: w["outcome"] for w in d["own_work"]}
        self.assertEqual(names, {"oneshot_job_finished": "false_alarm", "apt_install_remove": "quiet"})
        self.assertEqual(d["quiet"]["outcome"], "quiet")
        self.assertEqual(d["totals"]["own_work_false_alarm_pieces"], 1)

    def test_a_plan_outside_any_window_breaks_the_quiet(self):
        d = self.run_([plan("unit_failed", minute(50), "x")], works=[("apt_install_remove", 45, 46)])
        self.assertEqual(d["quiet"]["outcome"], "false_alarm")
        self.assertEqual(d["quiet"]["playbooks"], {"unit_failed": 1})

    def test_startup_plans_noise_and_new_template_are_apart(self):
        d = self.run_([plan("collector_stalled", minute(1)), plan("new_template", minute(50)),
                       plan("unit_failed", minute(50), unit="systemd-fsck@x.service")], noise={"systemd-fsck@x.service"})
        self.assertEqual(d["startup_plans"], 1)
        self.assertEqual(d["runner_noise_plans"], 1)
        self.assertEqual(d["quiet"]["outcome"], "quiet")

    def test_missing_files_are_invalid(self):
        self.assertEqual(S.score(Path(self.tmp.name) / "nothing")["outcome"], "invalid_run")

    def test_render_says_each_part(self):
        md = S.render(self.run_([disk_event(minute(20), S.SLOW)]))
        for word in ("quiet machine", "our own work", "slow fill", "sawtooth"):
            self.assertIn(word, md)


if __name__ == "__main__":
    unittest.main()
