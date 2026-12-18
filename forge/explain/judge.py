"""The judge of job H (lab part): a fixed fact checklist, plain string matching, no model.

    python3 -m forge.explain.judge --gen 'gen/**/explanations.jsonl' --run-id 1 --out forge-out

An explanation passes only if all of these hold: it is exactly the four lines; the CAUSE line holds one of
the true cause words; the DEVICE line holds one of the true device words; the APPS line names every
affected app; and nothing in the whole reply names an app or device that belongs to a different incident
and is not in this incident's own log lines (a made-up fact). The scoreboard ranks models by pass rate
and gives tokens per reply and passes per 1000 output tokens, so a small model that is as good as a big
one shows up.
"""
import argparse
import glob
import json
import math
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.explain import incidents as I  # noqa: E402
from forge.explain import prompts as P  # noqa: E402


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def has_word(text, w):
    return re.search(rf"(?<![a-z0-9]){re.escape(w)}", text.lower()) is not None


def check(inc, raw):
    """-> dict of booleans and the list of made-up names."""
    parts = P.parse(raw)
    if parts is None:
        return {"format": False, "cause": False, "device": False, "apps": False, "invented": [], "pass": False}
    t = inc["truth"]
    cause = any(has_word(parts["cause"], w) for w in t["cause_any"])
    device = any(has_word(parts["device"], w) for w in t["device_any"])
    apps = all(has_word(parts["apps"], a) for a in t["apps"])
    whole = " ".join(parts.values())
    invented = [w for w in inc["forbidden"] if has_word(whole, w)]
    return {"format": True, "cause": cause, "device": device, "apps": apps, "invented": invented,
            "pass": cause and device and apps and not invented}


def score(incs, rows):
    by = {i["id"]: i for i in incs}
    models = {}
    for r in rows:
        inc = by.get(r["incident"])
        if inc is None:
            continue
        m = models.setdefault(r["model"], {"n": 0, "pass": 0, "format": 0, "cause": 0, "device": 0, "apps": 0,
                                           "invented": 0, "tokens": 0, "seconds": 0.0, "failed": []})
        c = check(inc, r["raw"])
        m["n"] += 1
        m["tokens"] += r.get("tokens", 0)
        m["seconds"] += r.get("seconds", 0.0)
        for k in ("pass", "format", "cause", "device", "apps"):
            m[k] += c[k]
        m["invented"] += bool(c["invented"])
        if not c["pass"] and len(m["failed"]) < 6:
            why = ("format" if not c["format"] else "cause" if not c["cause"] else "device" if not c["device"]
                   else "apps" if not c["apps"] else "invented " + ",".join(c["invented"]))
            m["failed"].append(f"{r['incident']}: {why}")
    return models


def board_md(b):
    out = ["# Forge job H (lab part): explanation scoreboard", "",
           f"Run {b['run_id']}. {b['incidents']} synthetic incidents; each reply is checked against a fixed fact checklist by string "
           "matching. Pass = four-line format, true cause named, device named, every affected app named, nothing invented.", "",
           "| model | replies | pass (95% interval) | cause | device | apps | invented a fact | tokens per reply | passes per 1000 tokens |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, m in sorted(b["models"].items(), key=lambda kv: -kv[1]["pass"] / max(1, kv[1]["n"])):
        lo, hi = wilson(m["pass"], m["n"])
        tpr = m["tokens"] / max(1, m["n"])
        ppt = 1000 * m["pass"] / m["tokens"] if m["tokens"] else 0
        out.append(f"| {name} | {m['n']} | {m['pass']} ({100 * lo:.0f}% to {100 * hi:.0f}%) | {m['cause']} | {m['device']} | "
                   f"{m['apps']} | {m['invented']} | {tpr:.0f} | {ppt:.1f} |")
    for name, m in sorted(b["models"].items()):
        if m["failed"]:
            out += ["", f"{name}, first failures: " + "; ".join(m["failed"])]
    out += ["", "Lab only: nothing here reads a real incident or calls a hosted model. The explain line stays off until job K's gate "
                "passes for the model that wins here and the owner turns it on."]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gen", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    incs = I.load()
    rows = [json.loads(x) for f in sorted(glob.glob(a.gen, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not rows:
        raise SystemExit("no explanations")
    board = {"run_id": a.run_id, "incidents": len(incs), "models": score(incs, rows)}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


if __name__ == "__main__":
    sys.exit(main())
