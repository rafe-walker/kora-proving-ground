"""Unit tests for Forge job D (no model, no Rust): seeds, cleaning, the
fidelity gate and the scoring, with a fake matcher.

    python3 -m unittest discover -s forge/tests -t .
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.dialect import judge as J  # noqa: E402
from forge.dialect import plan as PL  # noqa: E402
from forge.dialect import rewrite as RW  # noqa: E402
from forge.dialect import seeds as SD  # noqa: E402

SEED = {"playbook": "disk_io_errors", "source": "Kmsg", "roles": [], "unit": None, "fields": {},
        "message": "I/O error, dev sdb, sector 123456 op 0x0:(READ)"}

RUST = '''
case!(
    disk_io_errors,
    ev(
        Source::Kmsg,
        "I/O error, dev sdb, sector 123456 op 0x0:(READ) flags 0x0"
    )
);
case!(
    pi_throttled,
    ev(Source::Journal, "throttled").with_field("pi", "get_throttled").with_field("state", "now")
);
case!(kvmd_down, ev(Source::Journal, "kvmd stopped").with_unit("kvmd.service"), &["pikvm"]);
'''


class SeedTests(unittest.TestCase):
    def test_parse(self):
        got = {s["playbook"]: s for s in SD.parse(RUST)}
        self.assertEqual(set(got), {"disk_io_errors", "pi_throttled", "kvmd_down"})
        self.assertEqual(got["pi_throttled"]["fields"], {"pi": "get_throttled", "state": "now"})
        self.assertEqual(got["kvmd_down"]["roles"], ["pikvm"])
        self.assertEqual(got["kvmd_down"]["unit"], "kvmd.service")


class RewriteTests(unittest.TestCase):
    def test_clean(self):
        raw = "1. Input/output error on dev sdb, sector 123456\n- I/O error, dev sdb, sector 123456 op 0x0:(READ)\n\nx\n"
        got = RW.clean(raw, SEED)
        self.assertEqual(got, ["Input/output error on dev sdb, sector 123456"])

    def test_fidelity_gate(self):
        self.assertTrue(RW.keeps_facts("error reading dev sdb sector 123456 (op 0x0:(READ))", SEED))
        self.assertFalse(RW.keeps_facts("the disk had a problem", SEED))

    def test_context_gate(self):
        self.assertFalse(RW.keeps_context("Critical error: application crashed", "openrc_service_crashed"))
        self.assertTrue(RW.keeps_context("OpenRC: service sshd crashed", "openrc_service_crashed"))
        self.assertTrue(RW.keeps_context("supervise-daemon: respawning too fast", "openrc_respawn_loop"))
        self.assertFalse(RW.keeps_context("Failed to select packages: foo", "alpine_pkg_missing"))
        self.assertTrue(RW.keeps_context("APK: unable to select packages", "alpine_pkg_missing"))
        # a playbook with no entry is never gated
        self.assertTrue(RW.keeps_context("the disk had a problem", "disk_io_errors"))

    def test_context_file_shape(self):
        for pb, words in RW.CONTEXT.items():
            self.assertTrue(words and all(w == w.lower() and w.strip() for w in words), pb)
        self.assertIn("openrc", RW.CONTEXT["openrc_respawn_loop"])
        self.assertIn("apkindex", RW.CONTEXT["apk_untrusted_key"])


class ScoreTests(unittest.TestCase):
    def test_score(self):
        replies = [{"playbook": "disk_io_errors", "style": 0, "model": "m",
                    "raw": "error on dev sdb sector 123456 op 0x0:(READ)\nstorage fault dev sdb 123456 op 0x0:\nfoo bar baz qux"}]

        def matcher(items):
            return {i["id"]: {"id": i["id"], "valid": True,
                              "playbooks": ["disk_io_errors"] if "error" in i["message"] else []} for i in items}

        stats, rows = J.score([SEED], replies, matcher)
        self.assertEqual(stats["candidates"], 3)
        # "foo bar baz qux" keeps none of the original numbers: dropped by the fidelity gate
        self.assertEqual(stats["gated_out"], 1)
        self.assertEqual(stats["scored"], 2)
        self.assertEqual(rows["disk_io_errors"]["n"], 2)
        self.assertEqual(rows["disk_io_errors"]["hit"], 1)
        self.assertEqual(len(rows["disk_io_errors"]["misses"]), 1)

    def test_context_dropped_is_not_a_miss(self):
        seed = {"playbook": "openrc_service_crashed", "source": "Journal", "roles": [], "unit": None, "fields": {},
                "message": "openrc: service sshd crashed (pid 123)"}
        replies = [{"playbook": "openrc_service_crashed", "style": 0, "model": "m",
                    "raw": "Critical error: application crashed (pid 123)\nrc-service: sshd crashed, pid 123\nunrelated text"}]

        def matcher(items):
            return {i["id"]: {"id": i["id"], "valid": True, "playbooks": ["openrc_service_crashed"]} for i in items}

        stats, rows = J.score([seed], replies, matcher)
        self.assertEqual(stats["candidates"], 3)
        self.assertEqual(stats["gated_out"], 1)  # facts lost
        self.assertEqual(stats["context_dropped"], 1)  # facts kept, tool word lost
        self.assertEqual(stats["scored"], 1)
        self.assertEqual(rows["openrc_service_crashed"]["n"], 1)
        self.assertEqual(rows["openrc_service_crashed"]["misses"], [])

    def test_wilson(self):
        lo, hi = J.wilson(8, 10)
        self.assertTrue(0.4 < lo < 0.8 < hi <= 1.0)


class PlanTests(unittest.TestCase):
    def test_pins(self):
        self.assertEqual(len(PL.pins()["flynnos"]["commit"]), 40)


if __name__ == "__main__":
    unittest.main()
