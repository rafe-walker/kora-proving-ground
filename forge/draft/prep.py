"""Stage one of job E: baseline replay and the list of targets.

    python3 -m forge.draft.prep --filter forge-draft --example clock_drift.toml --targets 12 --out prep-out
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.draft import corpus as C  # noqa: E402


def ask(filter_bin, reqs):
    r = subprocess.run([str(filter_bin)], input="".join(json.dumps(x) + "\n" for x in reqs), capture_output=True,
                       text=True, errors="replace", timeout=600, check=False)
    if r.returncode:
        raise RuntimeError(f"forge-draft exited {r.returncode}: {r.stderr[-300:]}")
    return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--filter", required=True)
    ap.add_argument("--example", required=True, type=Path)
    ap.add_argument("--targets", type=int, default=12)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    corpus = C.load()
    lines = C.all_lines(corpus)
    info, base = ask(a.filter, [{"op": "info"}, {"op": "replay", "id": "baseline", "draft": None, "lines": lines}])
    if not base.get("loaded"):
        raise SystemExit(f"the starter pack did not load: {base.get('error')}")
    baseline = base["matches"]
    todo = C.uncaught(corpus, baseline)[: a.targets]
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "corpus.json").write_text(json.dumps(corpus), encoding="utf-8")
    (a.out / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    (a.out / "targets.json").write_text(json.dumps(todo), encoding="utf-8")
    (a.out / "info.json").write_text(json.dumps({k: info[k] for k in ("verbs", "checks", "starter")}), encoding="utf-8")
    (a.out / "example.toml").write_text(a.example.read_text(encoding="utf-8"), encoding="utf-8")
    covered = sum(1 for s in corpus if s["playbook"] != "none" and any(baseline.get(ln["id"]) for ln in s["lines"]))
    print(f"prep: {len(corpus)} scenarios, {len(lines)} lines; starter pack already catches {covered}; "
          f"{len(todo)} targets chosen from the scenarios it misses")
    if not todo:
        raise SystemExit("no uncovered scenario to draft for")
    return 0


if __name__ == "__main__":
    sys.exit(main())
