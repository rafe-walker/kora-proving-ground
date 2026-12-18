"""Unit tests for Forge job C's static judge and verdict (no model, no VM).

    python3 -m unittest discover -s forge/tests -t .
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.factory import prompts as P  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
