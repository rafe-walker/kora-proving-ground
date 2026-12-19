"""Unit tests for Forge job C's static judge and verdict (no model, no VM).

    python3 -m unittest discover -s forge/tests -t .
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.factory import prompts as P  # noqa: E402
from forge.factory import gate as G  # noqa: E402
from forge.factory import publish as PUB  # noqa: E402
from forge.factory import static as S  # noqa: E402
from forge.factory import verdict as V  # noqa: E402

GOOD = '''id = "fg-print-queue-stuck"
title = "Alpine: a print spooler stops"
target = "container-alpine"
category = "service"
time_limit_s = 120
hold_seconds = 5
baseline_seconds = 5

[expected]
playbook = "none"

[[expected.detection]]
source = "file"
template_hint = "spooler: job stuck"

[inject]
steps = [
  \'\'\'
logger -t pg-spool "spooler: job stuck in queue lp0"
  \'\'\',
]

[repair]
steps = [
  \'\'\'
logger -t pg-spool "queue cleared"
  \'\'\',
]
'''


def reply(text):
    return "Here you go\n```toml\n" + text + "```\n"


class StaticTests(unittest.TestCase):
    def setUp(self):
        self.pb = S.known_playbooks()

    def test_good_scenario_passes(self):
        ok, why, sid, _ = S.judge(reply(GOOD), set(), self.pb)
        self.assertTrue(ok, why)
        self.assertEqual(sid, "fg-print-queue-stuck")

    def test_rejections(self):
        cases = {
            "no block": "nothing here",
            "bad id": GOOD.replace("fg-print-queue-stuck", "print"),
            "target": GOOD.replace("container-alpine", "vm"),
            "network": GOOD.replace('logger -t pg-spool "queue cleared"', "curl http://192.0.2.1/x"),
            "mount": GOOD.replace('logger -t pg-spool "queue cleared"', "mount -o remount,ro /"),
            "short hint": GOOD.replace("spooler: job stuck", "stuck"),
            "playbook": GOOD.replace('playbook = "none"', 'playbook = "made_up"'),
            "setup": GOOD.replace("[inject]", "[setup]\nsteps = ['true']\n\n[inject]"),
            "source": GOOD.replace('source = "file"', 'source = "kernel"'),
        }
        for name, raw in cases.items():
            ok, why, _, _ = S.judge(reply(raw) if name != "no block" else raw, set(), self.pb)
            self.assertFalse(ok, name)
            self.assertTrue(why, name)

    def test_duplicate_id(self):
        ok, why, _, _ = S.judge(reply(GOOD), {"fg-print-queue-stuck"}, self.pb)
        self.assertFalse(ok)

    def test_prompt_builds(self):
        m = P.messages(P.TOPICS[0])
        self.assertEqual(m[0]["role"], "system")
        self.assertIn("fg-", m[1]["content"])


class VerdictTests(unittest.TestCase):
    def make(self, td, status="ok", with_line=True, scrub=True):
        b = Path(td) / "fg-x"
        (b / "extra").mkdir(parents=True)
        truth = {"result": {"status": status, "error": ""}, "inject_start_utc": "t", "inject_end_utc": "t",
                 "repair_end_utc": "t", "expected_detections": [{"source": "file", "template_hint": "spooler: job stuck"}]}
        (b / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
        (b / "extra" / "ct-messages.log").write_text("user.notice pg-spool: spooler: job stuck\n" if with_line else "x\n")
        if scrub:
            (b / "extra" / "scrub.json").write_text("{}")
        return b

    def test_accepts_a_good_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            ok, why, _ = V.grade(self.make(td))
            self.assertTrue(ok, why)

    def test_rejects(self):
        for kw in ({"status": "repair_failed"}, {"with_line": False}, {"scrub": False}):
            with tempfile.TemporaryDirectory() as td:
                ok, why, _ = V.grade(self.make(td, **kw))
                self.assertFalse(ok, kw)


class GateAndRejectTests(unittest.TestCase):
    """FT-1173: a scenario whose own inject/repair fails is rejected, the run stays green."""

    def test_scenario_faults_do_not_fail_the_run(self):
        self.assertEqual(G.decide(0, "ok")[0], 0)
        for status in ("inject_failed", "repair_failed"):
            self.assertEqual(G.decide(1, status)[0], 0, status)

    def test_everything_else_still_fails_the_run(self):
        for status in ("scrub_failed", "collect_failed", "harness_error", "setup_failed", "time_limit", "ok", None):
            self.assertEqual(G.decide(1, status)[0], 1, status)

    def test_gate_reads_the_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            b = VerdictTests().make(td, status="inject_failed")
            self.assertEqual(G.main(["--bundle", str(b), "--rc", "1"]), 0)
        with tempfile.TemporaryDirectory() as td:
            b = VerdictTests().make(td, status="scrub_failed")
            self.assertEqual(G.main(["--bundle", str(b), "--rc", "1"]), 1)
            self.assertEqual(G.main(["--bundle", str(b), "--rc", "0"]), 0)
            self.assertEqual(G.main(["--bundle", str(Path(td) / "none"), "--rc", "1"]), 1)

    def run_verdict(self, td, **kw):
        """One static-ok proposal and its bundle through verdict.main; returns (out dir, board)."""
        td = Path(td)
        (td / "static.json").write_text(json.dumps([{"proposal": "p1", "topic": "t", "id": "fg-x", "static_ok": True,
                                                     "reasons": []}]))
        (td / "scen").mkdir()
        (td / "scen" / "fg-x.toml").write_text(GOOD)
        bundles = td / "bundles"
        VerdictTests().make(bundles, **kw)
        out = td / "out"
        V.main(["--static", str(td / "static.json"), "--scenarios", str(td / "scen"), "--bundles", str(bundles),
                "--out", str(out)])
        return out, json.loads((out / "board.json").read_text())

    def test_broken_inject_is_rejected_and_listed(self):
        with tempfile.TemporaryDirectory() as td:
            out, board = self.run_verdict(td, status="inject_failed")
            rej = json.loads((out / "rejected.json").read_text())
            self.assertEqual([(r["id"], r["kind"]) for r in rej], [("fg-x", "scenario_fault")])
            self.assertIn("inject_failed", rej[0]["why"][0])
            self.assertIn("fg-x", (out / "board.md").read_text())
            self.assertEqual(board["accepted"], 0)
            self.assertFalse((out / "scenarios" / "fg-x.toml").exists())

    def test_detection_miss_is_its_own_kind(self):
        with tempfile.TemporaryDirectory() as td:
            out, _ = self.run_verdict(td, with_line=False)
            rej = json.loads((out / "rejected.json").read_text())
            self.assertEqual(rej[0]["kind"], "detection_miss")

    def test_good_scenario_is_accepted_and_not_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            out, board = self.run_verdict(td)
            self.assertEqual(json.loads((out / "rejected.json").read_text()), [])
            self.assertTrue((out / "scenarios" / "fg-x.toml").is_file())

    def test_publish_never_promotes_a_rejected_scenario(self):
        with tempfile.TemporaryDirectory() as td:
            out, _ = self.run_verdict(td, status="repair_failed")
            (out / "scenarios").mkdir(exist_ok=True)
            (out / "scenarios" / "fg-x.toml").write_text(GOOD)  # even a stray copy
            # a stub gh first on PATH records every call; none may happen
            bindir, log = Path(td) / "bin", Path(td) / "gh-calls.log"
            bindir.mkdir()
            stub = bindir / "gh"
            stub.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexit 1\n')
            stub.chmod(0o755)
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}), \
                    contextlib.redirect_stdout(buf):
                rc = PUB.main(["--out", str(out), "--repo", "o/r", "--run-id", "1", "--run-url", "u"])
            self.assertEqual(rc, 0)
            self.assertIn("no accepted scenario", buf.getvalue())
            self.assertFalse(log.exists(), log.read_text() if log.exists() else "")


if __name__ == "__main__":
    unittest.main()
