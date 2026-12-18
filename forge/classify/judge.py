"""The judge of job G: no model grades anything.

    python3 -m forge.classify.judge --prep prep-in --labels 'gen/**/labels.jsonl' --tinyclass BIN \
        --run-id 1 --out forge-out

1. The teacher's label for a line counts only if both of its asks agree.
2. Trust is measured on lines with a known truth label: a class the teacher names is
   reliable only if its precision there is at least `min_precision`.
3. The lesson is every agreeing, reliable label on train and unlabelled lines (on a train
   line it must also equal the truth). The held-out test lines never enter it.
4. tinyclass (pure Rust, std only) learns the lesson, then is scored on the held-out
   truth lines and compared with always guessing the commonest class, and with the
   teacher itself.
"""
import argparse
import glob
import json
import math
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.classify import corpus as C  # noqa: E402


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def agreed(label_rows):
    """label_rows: dicts with id, ask, label -> {id: label} where both asks gave the same label."""
    by = {}
    for r in label_rows:
        by.setdefault(r["id"], {})[r["ask"]] = r["label"]
    return {i: v[0] for i, v in by.items() if 0 in v and 1 in v and v[0] == v[1]}


def reliable(lines, taught, min_precision, min_support=3):
    """Per class the teacher names on truth lines: (right, named). Reliable if precision is high enough."""
    stat = {}
    for ln in lines:
        lab = taught.get(ln["id"])
        if lab is None or ln["truth"] is None:
            continue
        s = stat.setdefault(lab, [0, 0])
        s[1] += 1
        s[0] += lab == ln["truth"]
    ok = {c for c, (r, n) in stat.items() if n >= min_support and r / n >= min_precision}
    return ok, stat


def lesson(lines, taught, ok):
    rows = []
    for ln in lines:
        lab = taught.get(ln["id"])
        if lab is None or lab not in ok or ln["split"] == "test":
            continue
        if ln["split"] == "train" and lab != ln["truth"]:
            continue
        rows.append((lab, ln))
    return rows


def tsv(rows):
    return "".join(f"{lab}\t{ln['source']}\t{ln['message'].replace(chr(9), ' ').replace(chr(10), ' ')}\n" for lab, ln in rows)


def run_tc(binary, *args):
    r = subprocess.run([str(binary), *args], capture_output=True, text=True, errors="replace", timeout=300, check=False)
    if r.returncode:
        raise RuntimeError(f"tinyclass {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prep", required=True, type=Path)
    ap.add_argument("--labels", required=True)
    ap.add_argument("--tinyclass", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    pins = C.PINS
    lines = [json.loads(x) for x in (a.prep / "lines.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [json.loads(x) for f in sorted(glob.glob(a.labels, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    taught = agreed(rows)
    ok, stat = reliable(lines, taught, pins["min_precision"])
    les = lesson(lines, taught, ok)
    a.out.mkdir(parents=True, exist_ok=True)
    test = [ln for ln in lines if ln["split"] == "test"]
    (a.out / "lesson.tsv").write_text(tsv(les), encoding="utf-8")
    (a.out / "test.tsv").write_text(tsv([(ln["truth"], ln) for ln in test]), encoding="utf-8")
    board = {"run_id": a.run_id, "lines": len(lines), "test_lines": len(test), "teacher_agreed": len(taught),
             "reliable_classes": sorted(ok), "teacher_precision": {c: stat[c] for c in sorted(stat)},
             "lesson_rows": len(les), "accepted": False}
    if les and test and len({lab for lab, _ in les}) >= 2:
        run_tc(a.tinyclass, "train", str(a.out / "lesson.tsv"), str(a.out / "model.tsv"))
        ev = json.loads(run_tc(a.tinyclass, "eval", str(a.out / "model.tsv"), str(a.out / "test.tsv")))
        counts = {}
        for ln in test:
            counts[ln["truth"]] = counts.get(ln["truth"], 0) + 1
        major = max(counts.values())
        teach_right = sum(1 for ln in test if taught.get(ln["id"]) == ln["truth"])
        teach_said = sum(1 for ln in test if ln["id"] in taught)
        lo, hi = wilson(ev["correct"], ev["n"])
        board.update({"eval": ev, "interval": [lo, hi], "majority": major / len(test),
                      "teacher_on_test": {"said": teach_said, "right": teach_right},
                      "accepted": lo > major / len(test)})
    else:
        board["note"] = "the lesson was too small or held one class; nothing was trained"
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    if not board["accepted"]:
        (a.out / "model.tsv").unlink(missing_ok=True)
    print(board_md(board))
    return 0


def board_md(b):
    out = ["# Forge job G: the tiny classifier", "",
           f"Run {b['run_id']}. {b['lines']} lines, {b['test_lines']} held out. The teacher's two asks agreed on {b['teacher_agreed']}; "
           f"reliable classes (precision on truth lines): {', '.join(b['reliable_classes']) or 'none'}; lesson of {b['lesson_rows']} rows.", ""]
    if "eval" in b:
        e = b["eval"]
        lo, hi = b["interval"]
        t = b["teacher_on_test"]
        out += [f"tinyclass (pure Rust, std only) scored **{e['correct']} of {e['n']}** held-out lines "
                f"({100 * e['correct'] / e['n']:.0f}%, interval {100 * lo:.0f}% to {100 * hi:.0f}%). "
                f"Always guessing the commonest class: {100 * b['majority']:.0f}%. The teacher itself: "
                f"{t['right']} right of {t['said']} it agreed on twice.", "",
                f"Accepted (interval floor above the commonest-class baseline): **{'yes' if b['accepted'] else 'no'}**.", "",
                "| class | right | held out |", "| --- | --- | --- |"]
        out += [f"| {c} | {r} | {n} |" for c, (r, n) in e["per_class"].items()]
    else:
        out.append(b.get("note", ""))
    out += ["", "Teacher precision by class on truth lines (right, named):"]
    out += [f"- {c}: {r} of {n}" for c, (r, n) in b["teacher_precision"].items()]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
