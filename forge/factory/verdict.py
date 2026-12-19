"""Stage two of the judge for job C: read the bundles the harness made.

    python3 -m forge.factory.verdict --static static-out/static.json --scenarios static-out/scenarios \
        --bundles bundles --run-id 1 --out verdict-out

The harness is the judge: a scenario is accepted only when its bundle shows
that it injected (status ok, an inject start time), produced every expected
line in the matching log, repaired (a repair end time, no repair_failed), and
passed the scrub (extra/scrub.json). No model is involved. Accepted
scenarios are copied to OUT/scenarios/ for the publish job.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

from forge.factory.gate import SCENARIO_FAULTS

SOURCE_FILES = {"file": ["extra/*.log", "extra/*.txt"], "journal": ["journal.jsonl"], "kernel": ["kmsg.txt"],
                "docker": ["docker-events.jsonl"]}


def corpus(bundle, source):
    text = []
    for pat in SOURCE_FILES.get(source, []):
        for p in sorted(bundle.glob(pat)):
            if p.name in ("truth-start.json", "scrub.json"):
                continue
            text.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(text)


def grade(bundle):
    """(ok, reasons, facts) for one bundle directory."""
    why, facts = [], {}
    tp = bundle / "truth.json"
    if not tp.is_file():
        return False, ["no bundle (the run did not finish)"], facts
    truth = json.loads(tp.read_text(encoding="utf-8"))
    status = truth.get("result", {}).get("status")
    facts["status"] = status
    if status != "ok":
        why.append(f"harness status {status}: {truth.get('result', {}).get('error', '')[:160]}")
    for key in ("inject_start_utc", "inject_end_utc", "repair_end_utc"):
        if not truth.get(key):
            why.append(f"{key} missing: the {key.split('_')[0]} phase did not complete")
    seen = []
    for det in truth.get("expected_detections", []):
        hint = det.get("template_hint", "")
        found = hint in corpus(bundle, det.get("source", ""))
        seen.append({"source": det.get("source"), "hint": hint, "found": found})
        if not found:
            why.append(f"expected line not in the {det.get('source')} log: {hint[:80]!r}")
    facts["detections"] = seen
    scrub = bundle / "extra" / "scrub.json"
    facts["scrubbed"] = scrub.is_file()
    if not scrub.is_file():
        why.append("the scrub did not run (no extra/scrub.json)")
    return (not why), why, facts


def kind_of(facts, why):
    """Why a harness-run scenario fell out: its own steps failed, or it did not prove itself."""
    if facts.get("status") in SCENARIO_FAULTS:
        return "scenario_fault"
    if facts.get("status") == "ok" and any(w.startswith("expected line") for w in why):
        return "detection_miss"
    return "not_proven"


def board_md(board):
    out = ["# Forge job C: scenario factory", "",
           f"Run {board['run_id']}. **{board['accepted']} of {board['proposals']} proposals** became accepted scenarios "
           f"({board['static_ok']} passed the static checks, {board['ran']} ran in the harness).", "",
           "| proposal | topic | static | harness | result |", "| --- | --- | --- | --- | --- |"]
    for r in board["rows"]:
        out.append(f"| `{r['proposal']}` | {r['topic'][:50]} | {'ok' if r['static_ok'] else 'no'} | {r['harness']} | {r['result']} |")
    out += ["", "Why proposals fell out:"]
    for k, v in sorted(board["reasons"].items(), key=lambda kv: -kv[1]):
        out.append(f"- {v} x {k}")
    rejected = board.get("rejected", [])
    if rejected:
        out += ["", f"Rejected ({len(rejected)}), none of them promoted:", "", "| scenario | kind | reason |", "| --- | --- | --- |"]
        for r in rejected:
            out.append(f"| `{r['id']}` | {r['kind']} | {'; '.join(r['why'])[:200].replace('|', '/')} |")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--static", required=True, type=Path)
    ap.add_argument("--scenarios", required=True, type=Path)
    ap.add_argument("--bundles", required=True, type=Path)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    static = json.loads(a.static.read_text(encoding="utf-8"))
    (a.out / "scenarios").mkdir(parents=True, exist_ok=True)
    rows, reasons, accepted, ran, rejected = [], {}, [], 0, []
    for v in static:
        row = {"proposal": v["proposal"], "topic": v["topic"], "id": v["id"], "static_ok": v["static_ok"],
               "harness": "-", "result": "rejected"}
        if not v["static_ok"]:
            for r in v["reasons"]:
                reasons[r[:90]] = reasons.get(r[:90], 0) + 1
            rejected.append({"id": v["id"], "proposal": v["proposal"], "kind": "static", "why": list(v["reasons"])})
        else:
            ran += 1
            bundle = next(iter(sorted(a.bundles.glob(f"**/{v['id']}"))), None) if a.bundles.is_dir() else None
            ok, why, facts = grade(bundle) if bundle else (False, ["no bundle (the run did not finish)"], {})
            row["harness"] = facts.get("status", "missing")
            if ok:
                row["result"] = "ACCEPTED"
                accepted.append(v["id"])
                shutil.copy2(a.scenarios / f"{v['id']}.toml", a.out / "scenarios" / f"{v['id']}.toml")
            else:
                for r in why:
                    reasons[r[:90]] = reasons.get(r[:90], 0) + 1
                row["why"] = why
                rejected.append({"id": v["id"], "proposal": v["proposal"], "kind": kind_of(facts, why), "why": why})
        rows.append(row)
    board = {"run_id": a.run_id, "proposals": len(static), "static_ok": sum(1 for v in static if v["static_ok"]),
             "ran": ran, "accepted": len(accepted), "accepted_ids": accepted, "rows": rows, "reasons": reasons,
             "rejected": rejected}
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "rejected.json").write_text(json.dumps(rejected, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


if __name__ == "__main__":
    sys.exit(main())
