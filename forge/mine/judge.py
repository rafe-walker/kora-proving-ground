"""The judge of job L: no model grades anything.

    python3 -m forge.mine.judge --src src --mined 'gen/**/mined.jsonl' --run-id 1 --out forge-out

A mined format is kept only when it appears literally on the cited line of the pinned source file, inside
a quoted string (a quote character comes before it on that line), is at least 8 characters with two
words, sits in the window the model was shown, and is new. Everything else is thrown away and counted:
`wrong line` (the text is in the file, on another line) or `invented` (it is nowhere in the file).
Kept formats become a catalogue (`catalogue.jsonl`) with a template where each placeholder is `*`.
"""
import argparse
import glob
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.mine import prompts as P  # noqa: E402

PLACEHOLDER = re.compile(r"%[-+ #0]*[0-9*]*(?:\.[0-9*]+)?(?:hh|h|ll|l|z|j|t)?[diouxXeEfgGcspn]|\{[^{}]*\}|%\([a-z_]+\)[sd]")


def template(fmt):
    t = re.sub(r"\*(?:\s*\*)+", "*", PLACEHOLDER.sub("*", fmt.replace("%%", "\x00")))
    return t.replace("\x00", "%").strip()


def judge_one(item, lines, win, seen, full_text):
    """-> (ok, stage). `lines` is the file as a list; `win` the window start/end."""
    n, fmt = item["line"], item["format"]
    if not win["start"] <= n <= win["end"]:
        return False, "outside the window"
    if len(fmt) < 8 or len(re.findall(r"[A-Za-z]{2,}", fmt)) < 2:
        return False, "too short or no words"
    src_line = lines[n - 1]
    i = src_line.find(fmt)
    if i < 0:
        return False, "wrong line" if fmt in full_text else "invented"
    if not re.search(r"[\"']", src_line[:i]):
        return False, "not inside a quoted string"
    if (win.get("source"), fmt) in seen:
        return False, "duplicate"
    return True, "kept"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--mined", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    srcs = {s["name"]: s for s in json.loads((a.src / "sources.json").read_text(encoding="utf-8"))}
    texts = {n: (a.src / f"{n}.txt").read_text(encoding="utf-8", errors="replace") for n in srcs}
    lines = {n: t.splitlines() for n, t in texts.items()}
    rows = [json.loads(x) for f in sorted(glob.glob(a.mined, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    seen, kept, stages = set(), [], {}
    per = {}
    for r in rows:
        if r["source"] not in srcs:
            continue
        win = {"start": r["start"], "end": r["end"], "source": r["source"]}
        p = per.setdefault((r["source"], r["model"]), {"windows": 0, "proposed": 0, "kept": 0})
        p["windows"] += 1
        for item in P.parse(r["raw"]):
            p["proposed"] += 1
            ok, stage = judge_one(item, lines[r["source"]], win, seen, texts[r["source"]])
            stages[stage] = stages.get(stage, 0) + 1
            if ok:
                seen.add((r["source"], item["format"]))
                p["kept"] += 1
                s = srcs[r["source"]]
                kept.append({"repo": s["repo"], "commit": s["commit"], "path": s["path"], "line": item["line"],
                             "format": item["format"], "template": template(item["format"]), "model": r["model"]})
    a.out.mkdir(parents=True, exist_ok=True)
    with open(a.out / "catalogue.jsonl", "w", encoding="utf-8") as f:
        for k in kept:
            f.write(json.dumps(k, ensure_ascii=False) + "\n")
    board = {"run_id": a.run_id, "proposed": sum(stages.values()), "kept": len(kept), "stages": stages,
             "per": [{"source": k[0], "model": k[1], **v} for k, v in sorted(per.items())],
             "examples": kept[:8]}
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


def board_md(b):
    out = ["# Forge job L: source mining", "",
           f"Run {b['run_id']}. A format counts only if it appears literally on the line the model cited, in the pinned open-source file. "
           f"**{b['kept']} of {b['proposed']}** proposed formats were kept.", "",
           "| source | model | windows read | proposed | kept |", "| --- | --- | --- | --- | --- |"]
    out += [f"| `{p['source']}` | {p['model']} | {p['windows']} | {p['proposed']} | {p['kept']} |" for p in b["per"]]
    out += ["", "Thrown away: " + (", ".join(f"{n} {k}" for k, n in sorted(b["stages"].items(), key=lambda kv: -kv[1]) if k != "kept") or "nothing")]
    if b["examples"]:
        out += ["", "Examples kept (template with `*` for each placeholder):", ""]
        out += [f"- `{e['path']}:{e['line']}` `{e['template'][:90]}`" for e in b["examples"]]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
