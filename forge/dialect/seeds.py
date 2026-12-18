"""Known fault lines for job D, taken from kora-core's own starter-pack tests.

    python3 -m forge.dialect.seeds --tests flynnos-src/crates/kora-core/tests/playbooks.rs --out seeds.jsonl

Each `case!(playbook, ev(Source::X, "message")...)` in kora-core's test file
is one known line and the playbook that must catch it. Cases built any other
way (detector findings, helper functions) are skipped: this reads text only,
it compiles and runs nothing. forge-dialect (the Rust filter) later checks
that Kora really matches every seed before anything is rewritten.
"""
import argparse
import json
import re
import sys
from pathlib import Path

CASE = re.compile(r'case!\(\s*(\w+)\s*,\s*ev\(\s*Source::(\w+)\s*,\s*"((?:[^"\\]|\\.)*)"\s*\)(.*?)\n\);|'
                  r'case!\(\s*(\w+)\s*,\s*ev\(\s*Source::(\w+)\s*,\s*"((?:[^"\\]|\\.)*)"\s*\)(.*?)\)\s*;', re.S)
FIELD = re.compile(r'\.with_field\(\s*"([^"]+)"\s*,\s*"([^"]*)"\s*\)')
UNIT = re.compile(r'\.with_unit\(\s*"([^"]+)"\s*\)')
ROLES = re.compile(r'&\[((?:\s*"[a-z_]+"\s*,?)+)\s*\]')


def unescape(s):
    return s.encode("utf-8").decode("unicode_escape") if "\\" in s else s


def parse(text):
    seeds, seen = [], set()
    for m in CASE.finditer(text):
        pb, src, msg, rest = (m.group(1), m.group(2), m.group(3), m.group(4)) if m.group(1) else \
            (m.group(5), m.group(6), m.group(7), m.group(8))
        if pb in seen:
            continue
        seen.add(pb)
        roles = []
        rm = ROLES.search(rest)
        if rm:
            roles = re.findall(r'"([a-z_]+)"', rm.group(1))
        unit = UNIT.search(rest)
        seeds.append({"playbook": pb, "source": src, "message": unescape(msg), "roles": roles,
                      "unit": unit.group(1) if unit else None,
                      "fields": dict(FIELD.findall(rest))})
    return seeds


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tests", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    seeds = parse(a.tests.read_text(encoding="utf-8"))
    a.out.write_text("".join(json.dumps(s, sort_keys=True) + "\n" for s in seeds), encoding="utf-8")
    print(f"{len(seeds)} seeds")
    return 0 if seeds else 1


if __name__ == "__main__":
    sys.exit(main())
