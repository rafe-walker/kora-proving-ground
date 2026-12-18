"""Pick the mutant tasks a run will work on.

    python3 -m forge.mutants.pick --tasks all-tasks.jsonl --count 6 --out tasks.jsonl

Input: task records made by the smoke repo's extract_tasks.py from
cargo-mutants survivors. A task is kept when a small model can fairly be
asked about it: pure code (no I/O), a short function, a prompt that fits,
a binary operator, a replaced body or a deleted match arm, outside test
code. At most one mutant per source line. The pick is deterministic and
round-robins over files so one file cannot take every slot.
"""
import argparse
import json
import sys
from pathlib import Path

GENRES = {"BinaryOperator", "FnValue", "MatchArm"}
MAX_FN_LINES = 40
MAX_PROMPT_TOKENS = 1600


def eligible(rec):
    f = rec.get("features") or {}
    return (not rec.get("in_test_code") and not f.get("touches_io") and not f.get("in_main_rs")
            and f.get("fn_lines", 999) <= MAX_FN_LINES
            and rec.get("prompt_tokens_trimmed", 99999) <= MAX_PROMPT_TOKENS
            and rec.get("mutant_genre") in GENRES)


def pick(records, count):
    seen, by_file = set(), {}
    for r in sorted(records, key=lambda r: (r["file"], r["line"], r["id"])):
        if not eligible(r) or (r["file"], r["line"]) in seen:
            continue
        seen.add((r["file"], r["line"]))
        by_file.setdefault(r["file"], []).append(r)
    out = []
    files = sorted(by_file)
    while len(out) < count and any(by_file.values()):
        for f in files:
            if by_file[f] and len(out) < count:
                out.append(by_file[f].pop(0))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tasks", required=True, type=Path)
    ap.add_argument("--count", required=True, type=int)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--mutants-out", type=Path, default=None, help="cargo-mutants mutants.out, for the summary")
    ap.add_argument("--summary", type=Path, default=None)
    a = ap.parse_args(argv)
    recs = [json.loads(x) for x in a.tasks.read_text(encoding="utf-8").splitlines() if x.strip()]
    chosen = pick(recs, a.count)
    a.out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in chosen), encoding="utf-8")
    if a.summary:
        counts = {}
        if a.mutants_out and (a.mutants_out / "outcomes.json").is_file():
            data = json.loads((a.mutants_out / "outcomes.json").read_text(encoding="utf-8"))
            for o in data.get("outcomes", []):
                if isinstance(o.get("scenario"), dict) and "Mutant" in o["scenario"]:
                    counts[o.get("summary")] = counts.get(o.get("summary"), 0) + 1
        a.summary.write_text(json.dumps({"total": sum(counts.values()), "missed": counts.get("MissedMutant", 0),
                                         "caught": counts.get("CaughtMutant", 0), "unviable": counts.get("Unviable", 0),
                                         "timeout": counts.get("Timeout", 0), "fair": sum(1 for r in recs if eligible(r)),
                                         "picked": len(chosen)}), encoding="utf-8")
    print(f"{len(recs)} survivors, {sum(1 for r in recs if eligible(r))} fair, {len(chosen)} picked")
    if not chosen:
        print("nothing to work on", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
