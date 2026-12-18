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

    def test_wilson(self):
        lo, hi = J.wilson(8, 10)
        self.assertTrue(0.4 < lo < 0.8 < hi <= 1.0)


class PlanTests(unittest.TestCase):
    def test_pins(self):
        self.assertEqual(len(PL.pins()["flynnos"]["commit"]), 40)


if __name__ == "__main__":
    unittest.main()
