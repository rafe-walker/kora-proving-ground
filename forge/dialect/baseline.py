"""Keep the seeds Kora really matches, today, with their own playbook.

    python3 -m forge.dialect.baseline --seeds seeds.jsonl --filter forge-dialect --out kept.jsonl [--limit N]

Only log-sourced seeds count (lines a device really writes), and only those
that match their own playbook unchanged: a seed Kora misses already has
nothing to say about wording.
"""
import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.dialect import matcher as M  # noqa: E402

PINS = Path(__file__).resolve().parent / "pins.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", required=True, type=Path)
    ap.add_argument("--filter", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    sources = set(json.loads(PINS.read_text(encoding="utf-8"))["log_sources"])
    seeds = [json.loads(x) for x in a.seeds.read_text(encoding="utf-8").splitlines() if x.strip()]
    seeds = [s for s in seeds if s["source"] in sources]
    got = M.match(a.filter, [M.item(s, s["playbook"], s["message"]) for s in seeds])
    kept, dropped = [], []
    for s in seeds:
        r = got.get(s["playbook"], {})
        (kept if r.get("valid") and s["playbook"] in r.get("playbooks", []) else dropped).append(s)
    if a.limit:
        kept = kept[:a.limit]
    a.out.write_text("".join(json.dumps(s, sort_keys=True) + "\n" for s in kept), encoding="utf-8")
    print(f"baseline: {len(seeds)} log seeds, {len(kept)} kept, dropped: {[s['playbook'] for s in dropped]}")
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
