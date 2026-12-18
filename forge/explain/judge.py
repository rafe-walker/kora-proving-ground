"""The judge of job H (lab part): a fixed fact checklist, plain string matching, no model.

    python3 -m forge.explain.judge --filter forge-explain --gen 'gen/**/explanations.jsonl' --run-id 1 --out forge-out

Kora's own answer check comes first (the filter's `finish` op): the reply must be exactly Kora's three
lines WHAT, CAUSE and CHECK, in plain text, with no instruction, echo or unknown placeholder. Then, on
what Kora accepts with the real names put back: the WHAT and CAUSE lines hold one of the true cause
words; the WHAT line holds one of the true device words (the machine's failing part, FT-1177); and
nothing in the whole reply names an app that belongs to a different incident and is not in this
incident's own log lines (a made-up fact). Kora's format has no apps line, so the apps are not scored.
The scoreboard ranks models by pass rate and gives tokens per reply and passes per 1000 output tokens.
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


def check(inc, shown):
    """`shown` is the text Kora accepted (names put back), or None when Kora dropped the reply.
    -> dict of booleans and the list of made-up names."""
    parts = P.parts(shown)
    if parts is None:
        return {"format": False, "cause": False, "device": False, "invented": [], "pass": False}
    t = inc["truth"]
    cause = any(has_word(parts["what"] + " " + parts["cause"], w) for w in t["cause_any"])
    device = any(has_word(parts["what"], w) for w in t["device_any"])
    whole = " ".join(parts.values())
    invented = [w for w in inc["forbidden"] if has_word(whole, w)]
    return {"format": True, "cause": cause, "device": device, "invented": invented,
            "pass": cause and device and not invented}


def finish(incs, rows, filter_bin):
    """Kora's verdict on each reply: {(incident, ask, model): shown text or None}."""
    by = {i["id"]: i for i in incs}
    rows = [r for r in rows if r["incident"] in by]
    replies = P.ask(filter_bin, [P.request("finish", by[r["incident"]], r["raw"]) for r in rows]) if rows else []
    return {(r["incident"], r.get("ask"), r["model"]): (x["text"] if x.get("ok") else None)
            for r, x in zip(rows, replies)}


def score(incs, rows, shown):
    by = {i["id"]: i for i in incs}
    models = {}
    for r in rows:
        inc = by.get(r["incident"])
        if inc is None:
            continue
        m = models.setdefault(r["model"], {"n": 0, "pass": 0, "format": 0, "cause": 0, "device": 0,
                                           "invented": 0, "tokens": 0, "seconds": 0.0, "failed": []})
        c = check(inc, shown.get((r["incident"], r.get("ask"), r["model"])))
        m["n"] += 1
        m["tokens"] += r.get("tokens", 0)
        m["seconds"] += r.get("seconds", 0.0)
        for k in ("pass", "format", "cause", "device"):
            m[k] += c[k]
        m["invented"] += bool(c["invented"])
        if not c["pass"] and len(m["failed"]) < 6:
            why = ("format" if not c["format"] else "cause" if not c["cause"] else "device" if not c["device"]
                   else "invented " + ",".join(c["invented"]))
            m["failed"].append(f"{r['incident']}: {why}")
    return models


def board_md(b):
    out = ["# Forge job H (lab part): explanation scoreboard", "",
           f"Run {b['run_id']}. {b['incidents']} synthetic incidents; each reply goes through Kora's own answer check "
           "(three lines WHAT, CAUSE, CHECK), then a fixed fact checklist by string matching. Pass = accepted by Kora, true cause "
           "named, device named in WHAT, nothing invented.", "",
           "| model | replies | pass (95% interval) | accepted by Kora | cause | device in WHAT | invented a fact | tokens per reply | passes per 1000 tokens |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, m in sorted(b["models"].items(), key=lambda kv: -kv[1]["pass"] / max(1, kv[1]["n"])):
        lo, hi = wilson(m["pass"], m["n"])
        tpr = m["tokens"] / max(1, m["n"])
        ppt = 1000 * m["pass"] / m["tokens"] if m["tokens"] else 0
        out.append(f"| {name} | {m['n']} | {m['pass']} ({100 * lo:.0f}% to {100 * hi:.0f}%) | {m['format']} | "
                   f"{m['cause']} | {m['device']} | {m['invented']} | {tpr:.0f} | {ppt:.1f} |")
    for name, m in sorted(b["models"].items()):
        if m["failed"]:
            out += ["", f"{name}, first failures: " + "; ".join(m["failed"])]
    out += ["", "Lab only: nothing here reads a real incident or calls a hosted model. The explain line stays off until job K's gate "
                "passes for the model that wins here and the owner turns it on."]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--filter", required=True, help="the forge-explain filter built by prep")
    ap.add_argument("--gen", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    incs = I.load()
    rows = [json.loads(x) for f in sorted(glob.glob(a.gen, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not rows:
        raise SystemExit("no explanations")
    shown = finish(incs, rows, a.filter)
    board = {"run_id": a.run_id, "incidents": len(incs), "models": score(incs, rows, shown)}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


if __name__ == "__main__":
    sys.exit(main())
