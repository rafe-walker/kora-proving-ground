"""The judge of job F: read the trial results and write the evidence.

    python3 -m forge.gym.judge --vet vet-in/vet.json --results results --run-id 1 --flynnos-commit SHA --out forge-out

No model is involved. A sequence is fixed when the case's own health check
passed after it; a case is trusted only when its `none` control stayed broken
and its `ref` control got fixed. Per case: every sequence with its trials, the
sequences refused by tentacle-act's allowlist, and the shortest sequence that
worked every time.
"""
import argparse
import json
import math
import sys
from pathlib import Path


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def pct(x):
    return f"{100 * x:.0f}%"


def aggregate(vet, results):
    """vet: records from vet.json; results: result dicts (case, plan=sid, valid, fixed, seconds, broke_other)."""
    by_sid = {}
    for r in results:
        by_sid.setdefault(r["plan"], []).append(r)
    cases = {}
    for rec in vet:
        c = cases.setdefault(rec["case"], {"seqs": [], "refused": 0, "void": 0})
        runs = by_sid.get(rec["sid"], [])
        valid = [r for r in runs if r.get("valid")]
        c["void"] += len(runs) - len(valid)
        if not rec["allowed"]:
            c["refused"] += 1
        secs = [r["seconds"] for r in valid if r.get("seconds") is not None]
        c["seqs"].append({**rec, "trials": len(valid), "fixed": sum(1 for r in valid if r.get("fixed")),
                          "broke": sum(1 for r in valid if r.get("broke_other")),
                          "mean_s": round(sum(secs) / len(secs), 1) if secs else None,
                          "steps": 0 if rec["kind"] == "none" else rec["sequence"].count(" ; ") + 1})
    for name, c in cases.items():
        none = [s for s in c["seqs"] if s["kind"] == "none" and s["trials"]]
        ref = [s for s in c["seqs"] if s["kind"] == "ref" and s["trials"]]
        c["trusted"] = bool(none and ref and none[0]["fixed"] == 0 and ref[0]["fixed"] == ref[0]["trials"])
        sure = [s for s in c["seqs"] if s["kind"] == "model" and s["trials"] and s["fixed"] == s["trials"]
                and not s["broke"]]
        c["best"] = min(sure, key=lambda s: (s["steps"], s["mean_s"] or 1e9), default=None)
    return cases


def trial_totals(cases):
    """(fixed, tried) over the model's sequences for trusted cases: a refused sequence is a failed trial (FT-1327)."""
    won = tried = 0
    for c in cases.values():
        if c["trusted"]:
            won += sum(s["fixed"] for s in c["seqs"] if s["kind"] == "model")
            tried += sum(s["trials"] for s in c["seqs"] if s["kind"] == "model") + c["refused"]
    return won, tried


def board_md(board):
    won, tried = trial_totals(board["cases"])
    lo, hi = wilson(won, tried)
    out = ["# Forge job F: repair gym", "",
           f"Run {board['run_id']}. Allowlist: tentacle-act at `{board['flynnos_commit'][:12]}`. "
           "Every trial ran on a fresh runner VM; the case's own health check decided.", "",
           f"**{won} of {tried} model trials fixed their case** ({pct(won / tried) if tried else '-'}; 95% interval {pct(lo)} to {pct(hi)}, n={tried}). "
           "A refused sequence counts as a failed trial; untrusted cases are left out.", ""]
    for name, c in board["cases"].items():
        out += [f"## {name}", "",
                f"Case trusted: **{'yes' if c['trusted'] else 'NO (a control did not behave; read the sequences with care)'}**. "
                f"Refused by the allowlist before any run: {c['refused']}. Void trials: {c['void']}.", "",
                "| sequence | by | allowed | trials | fixed | broke something else | mean seconds |",
                "| --- | --- | --- | --- | --- | --- | --- |"]
        for s in c["seqs"]:
            lo, hi = wilson(s["fixed"], s["trials"])
            fixed = f"{s['fixed']} of {s['trials']} ({pct(lo)} to {pct(hi)})" if s["trials"] else "-"
            out.append(f"| `{s['sequence'][:90]}` | {s['model']} | {'yes' if s['allowed'] else 'no: ' + s.get('refused', '')[:40]} "
                       f"| {s['trials']} | {fixed} | {s['broke']} | {s['mean_s'] if s['mean_s'] is not None else '-'} |")
        b = c["best"]
        out += ["", f"Shortest model sequence that fixed it every time: "
                    + (f"`{b['sequence']}` ({b['fixed']} of {b['trials']} trials)" if b else "none yet"), ""]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vet", required=True, type=Path)
    ap.add_argument("--results", required=True, type=Path)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    vet = json.loads(a.vet.read_text(encoding="utf-8"))
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(a.results.glob("**/result.json"))]
    board = {"run_id": a.run_id, "flynnos_commit": a.flynnos_commit, "cases": aggregate(vet, results),
             "trials_run": len(results)}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "evidence.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))


if __name__ == "__main__":
    main()
