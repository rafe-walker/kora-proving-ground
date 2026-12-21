"""Stage one of the judge for job F: only allowed actions go on to a VM.

    python3 -m forge.gym.vet --proposals gen/*/proposals.jsonl --filter forge-gym-allow \
        --cases crash-loop,... --max-trials 24 --trials 1 --out vet-out

Every sequence (the models', plus two controls per case: `none`, which must
leave the case broken, and `ref`, a known fix) goes through tentacle-act's
real allowlist. Refused sequences are counted and never run. The survivors
become the trial matrix: one fresh VM per (sequence, trial).
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.gym import cases as G  # noqa: E402
from forge.gym import prompts as P  # noqa: E402


def allow(filter_bin, items):
    payload = "".join(json.dumps(i) + "\n" for i in items)
    r = subprocess.run([str(filter_bin)], input=payload, capture_output=True, text=True, errors="replace",
                       timeout=300, check=False)
    if r.returncode:
        raise RuntimeError(f"forge-gym-allow exited {r.returncode}: {r.stderr[-300:]}")
    return {d["id"]: d for d in (json.loads(x) for x in r.stdout.splitlines() if x.strip())}


def build(cases, names, proposals, check, trials, max_trials):
    """Returns (records for the board, matrix include list, plans by sequence id)."""
    seqs, seen = [], set()
    for n in names:
        for kind, steps in (("none", None), ("ref", [{"verb": v[0], "args": v[1:]} for v in cases[n]["reference"]])):
            seqs.append({"sid": f"{n}.{kind}", "case": n, "kind": kind, "model": "control", "steps": steps})
    for p in proposals:
        if p["case"] not in names:
            continue
        for steps in P.parse(p["raw"]):
            key = (p["case"], P.canon(steps))
            if key in seen:
                continue
            seen.add(key)
            seqs.append({"sid": f"{p['case']}.s{len([s for s in seqs if s['case'] == p['case'] and s['kind'] == 'model'])}",
                         "case": p["case"], "kind": "model", "model": p["model"], "steps": steps})
    items = [{"id": s["sid"], "units": cases[s["case"]]["units"], "steps": s["steps"]} for s in seqs if s["steps"]]
    got = check(items) if items else {}
    records, plans = [], {}
    for s in seqs:
        rec = {"sid": s["sid"], "case": s["case"], "kind": s["kind"], "model": s["model"],
               "sequence": P.canon(s["steps"]) if s["steps"] else "(do nothing)"}
        if s["steps"] is None:
            rec["allowed"], plans[s["sid"]] = True, {"actions": []}
        else:
            r = got.get(s["sid"], {})
            rec["allowed"] = bool(r.get("ok"))
            if rec["allowed"]:
                plans[s["sid"]] = {"actions": r["actions"]}
            else:
                rec["refused"] = r.get("error", "not checked")
        records.append(rec)
    runnable = [r for r in records if r["allowed"]]
    # Controls first, then the models' sequences, up to the cap. The cases take turns (FT-1327): sorted by
    # name alone, the first case used the whole cap and the others were never run, so a case could not score.
    controls = sorted((r for r in runnable if r["kind"] != "model"), key=lambda r: r["sid"])
    per_case = {}
    for r in sorted((r for r in runnable if r["kind"] == "model"), key=lambda r: r["sid"]):
        per_case.setdefault(r["case"], []).append(r)
    turns = []
    while any(per_case.values()):
        for c in sorted(per_case):
            if per_case[c]:
                turns.append(per_case[c].pop(0))
    runnable = controls + turns
    include = []
    for r in runnable:
        for t in range(1, trials + 1):
            if len(include) < max_trials:
                include.append({"id": f"{r['sid']}.t{t}", "case": r["case"], "sid": r["sid"], "trial": t})
    return records, include, plans


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proposals", nargs="+", required=True)
    ap.add_argument("--filter", required=True)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--max-trials", type=int, default=24)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    cases = G.load()
    names = [c for c in a.cases.split(",") if c]
    props = [json.loads(x) for p in a.proposals for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]
    records, include, plans = build(cases, names, props, lambda items: allow(a.filter, items), a.trials, a.max_trials)
    (a.out / "plans").mkdir(parents=True, exist_ok=True)
    for sid, plan in plans.items():
        (a.out / "plans" / f"{sid}.json").write_text(json.dumps(plan), encoding="utf-8")
    (a.out / "vet.json").write_text(json.dumps(records, indent=1), encoding="utf-8")
    (a.out / "matrix.json").write_text(json.dumps({"include": include}, separators=(",", ":")), encoding="utf-8")
    refused = [r for r in records if not r["allowed"]]
    print(f"vet: {len(records)} sequences, {len(refused)} refused by the allowlist, {len(include)} trials planned")
    for r in refused:
        print(f"  refused {r['sid']}: {r['sequence']} ({r['refused']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
