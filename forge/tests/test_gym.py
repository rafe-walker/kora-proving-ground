"""Unit tests for Forge job F (no model, no VM): cases, parsing, vetting
with a fake allowlist, and the evidence board.

    python3 -m unittest discover -s forge/tests -t .
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from forge.gym import cases as G  # noqa: E402
from forge.gym import judge as J  # noqa: E402
from forge.gym import prompts as P  # noqa: E402
from forge.gym import vet as V  # noqa: E402


class CaseTests(unittest.TestCase):
    def test_cases_load(self):
        c = G.load()
        self.assertEqual(set(c), {"crash-loop", "timer-stopped", "unit-failed-once"})
        for case in c.values():
            self.assertTrue(case["inject"] and case["cleanup"] and case["health"].strip())
            self.assertTrue(case["reference"])

    def test_reference_units_are_on_the_case_list(self):
        for case in G.load().values():
            for step in case["reference"]:
                self.assertIn(step[1], case["units"])


class ParseTests(unittest.TestCase):
    def test_parse(self):
        raw = 'Sure!\n[[{"verb":"restart_unit","args":["a.service"]}],[{"verb":"stop_unit","args":["a.service"]},{"verb":"start_unit","args":["a.service"]}]]'
        got = P.parse(raw)
        self.assertEqual(len(got), 2)
        self.assertEqual(P.canon(got[1]), "stop_unit a.service ; start_unit a.service")

    def test_parse_rejects_junk(self):
        self.assertEqual(P.parse("no json"), [])
        self.assertEqual(P.parse('[[{"verb":3}]]'), [])
        self.assertEqual(P.parse('[[{"verb":"x","args":[1]}]]'), [])


class VetTests(unittest.TestCase):
    def test_build(self):
        cases = G.load()
        raw = ('[[{"verb":"stop_unit","args":["pg-crashloop.service"]}],'
               '[{"verb":"reboot_if_needed","args":[]}],'
               '[{"verb":"stop_unit","args":["pg-crashloop.service"]}]]')
        props = [{"case": "crash-loop", "model": "m", "raw": raw}]

        def check(items):
            return {i["id"]: ({"id": i["id"], "ok": True, "actions": [{"kind": "exec", "argv": ["/x"]}]}
                              if i["steps"][0]["verb"] != "reboot_if_needed"
                              else {"id": i["id"], "ok": False, "at": 0, "error": "verb is not on the helper's allowlist"})
                    for i in items}

        records, include, plans = V.build(cases, ["crash-loop"], props, check, 2, 12)
        kinds = [r["kind"] for r in records]
        self.assertEqual(kinds.count("none"), 1)
        self.assertEqual(kinds.count("ref"), 1)
        self.assertEqual(kinds.count("model"), 2)  # the duplicate is dropped
        refused = [r for r in records if not r["allowed"]]
        self.assertEqual(len(refused), 1)
        self.assertNotIn(refused[0]["sid"], plans)
        # controls come first; 3 runnable sequences x 2 trials
        self.assertEqual(len(include), 6)
        self.assertTrue(include[0]["sid"].endswith((".none", ".ref")))

    def test_cap(self):
        cases = G.load()
        records, include, plans = V.build(cases, ["crash-loop", "timer-stopped"], [],
                                          lambda items: {i["id"]: {"id": i["id"], "ok": True, "actions": []} for i in items},
                                          3, 5)
        self.assertEqual(len(include), 5)


    def test_the_cases_take_turns_under_the_cap(self):
        # FT-1327: sorted by name, the first case used the whole cap and the others got no trial at all
        cases = G.load()
        names = ["crash-loop", "timer-stopped", "unit-failed-once"]
        props = []
        for n in names:
            u = cases[n]["units"][0]
            seqs = [[{"verb": v, "args": [u]}] for v in ("restart_unit", "stop_unit", "start_unit", "reset_failed")]
            props.append({"case": n, "model": "m", "raw": json.dumps(seqs)})
        ok = lambda items: {i["id"]: {"id": i["id"], "ok": True, "actions": []} for i in items}  # noqa: E731
        _, include, _ = V.build(cases, names, props, ok, 1, 12)   # 6 controls, then 6 model trials
        self.assertEqual(len(include), 12)
        model = [i for i in include if ".s" in i["sid"]]
        self.assertEqual({c: sum(1 for i in model if i["case"] == c) for c in names}, {c: 2 for c in names})
        _, include, _ = V.build(cases, names, props, ok, 1, 24)   # all 6 controls and all 12 model sequences fit
        self.assertEqual(len(include), 18)


class BoardTests(unittest.TestCase):
    def test_aggregate(self):
        vet = [
            {"sid": "c.none", "case": "c", "kind": "none", "model": "control", "sequence": "(do nothing)", "allowed": True},
            {"sid": "c.ref", "case": "c", "kind": "ref", "model": "control", "sequence": "stop_unit a.service", "allowed": True},
            {"sid": "c.s0", "case": "c", "kind": "model", "model": "m", "sequence": "stop_unit a.service", "allowed": True},
            {"sid": "c.s1", "case": "c", "kind": "model", "model": "m", "sequence": "reboot", "allowed": False, "refused": "x"},
        ]
        res = [{"plan": "c.none", "valid": True, "fixed": False, "seconds": 5, "broke_other": False},
               {"plan": "c.ref", "valid": True, "fixed": True, "seconds": 6, "broke_other": False},
               {"plan": "c.s0", "valid": True, "fixed": True, "seconds": 7, "broke_other": False},
               {"plan": "c.s0", "valid": False}]
        c = J.aggregate(vet, res)["c"]
        self.assertTrue(c["trusted"])
        self.assertEqual(c["refused"], 1)
        self.assertEqual(c["void"], 1)
        self.assertEqual(c["best"]["sid"], "c.s0")
        md = J.board_md({"run_id": "1", "flynnos_commit": "a" * 40, "cases": {"c": c}})
        self.assertIn("Case trusted: **yes**", md)
        self.assertIn("1 of 2 model trials fixed their case", md)  # the refused sequence is a failed trial
        self.assertEqual(J.trial_totals({"c": c}), (1, 2))

    def test_untrusted_when_control_fails(self):
        vet = [{"sid": "c.none", "case": "c", "kind": "none", "model": "control", "sequence": "(do nothing)", "allowed": True},
               {"sid": "c.ref", "case": "c", "kind": "ref", "model": "control", "sequence": "x", "allowed": True}]
        res = [{"plan": "c.none", "valid": True, "fixed": True, "seconds": 1, "broke_other": False},
               {"plan": "c.ref", "valid": True, "fixed": True, "seconds": 1, "broke_other": False}]
        self.assertFalse(J.aggregate(vet, res)["c"]["trusted"])


if __name__ == "__main__":
    unittest.main()
