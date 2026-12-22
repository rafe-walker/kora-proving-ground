"""The deterministic judge of job D: does Kora still pick the same playbook?

    python3 -m forge.dialect.judge --seeds kept.jsonl --rewrites gen/*/rewrites.jsonl --filter forge-dialect \
        --gen-meta gen/*/gen.json --run-id 1 --flynnos-commit SHA --out forge-out

Each rewrite passes a fidelity gate (it keeps the original's numbers, names
and paths) and is then run through Kora's real matcher. Detected means the
seed's playbook is among the playbooks that match. The label is known by
construction, so a miss is a recorded weakness. The score per playbook is the
detected share with a Wilson interval; the misses are listed as brittle matches.
"""
import argparse
import json
import math
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.dialect import matcher as M  # noqa: E402
from forge.dialect import rewrite as RW  # noqa: E402

STYLES = json.loads((Path(__file__).resolve().parent / "pins.json").read_text(encoding="utf-8"))["styles"]
MAX_MISSES = 4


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


def score(seeds, replies, matcher):
    """Pure scoring: replies are dicts with playbook, style, model, raw."""
    by_pb = {s["playbook"]: s for s in seeds}
    items, meta = [], {}
    stats = {"replies": len(replies), "candidates": 0, "gated_out": 0, "context_dropped": 0, "scored": 0}
    for ri, r in enumerate(replies):
        seed = by_pb.get(r["playbook"])
        if not seed:
            continue
        for ci, text in enumerate(RW.clean(r["raw"], seed)):
            stats["candidates"] += 1
            if not RW.keeps_facts(text, seed):
                stats["gated_out"] += 1
                continue
            if not RW.keeps_context(text, seed["playbook"]):
                stats["context_dropped"] += 1
                continue
            sid = f"r{ri}c{ci}"
            items.append(M.item(seed, sid, text))
            meta[sid] = {"playbook": seed["playbook"], "style": r["style"], "model": r["model"], "text": text}
    got = matcher(items)
    rows = {}
    for sid, m in meta.items():
        res = got.get(sid, {})
        pb = rows.setdefault(m["playbook"], {"n": 0, "hit": 0, "invalid": 0, "other": 0, "misses": [], "styles": {}})
        if not res.get("valid"):
            pb["invalid"] += 1
            continue
        pb["n"] += 1
        stats["scored"] += 1
        st = pb["styles"].setdefault(m["style"], [0, 0])
        st[1] += 1
        matched = res.get("playbooks", [])
        if m["playbook"] in matched:
            pb["hit"] += 1
            st[0] += 1
        else:
            pb["other"] += bool(matched)
            if len(pb["misses"]) < MAX_MISSES:
                pb["misses"].append({"text": m["text"], "style": m["style"], "matched": matched})
    return stats, rows


def board_md(board):
    s = board["stats"]
    out = ["# Forge job D: dialect fuzzing", "",
           f"Run {board['run_id']}. Kora: kora-core `{board['flynnos_commit'][:12]}`. Models: {', '.join(board['models'])}.", "",
           f"{s['scored']} rewrites scored ({s['candidates']} proposed, {s['gated_out']} dropped by the fidelity gate, "
           f"{s.get('context_dropped', 0)} dropped by the context gate: they lost the tool words of their playbook and are not misses). "
           f"Overall robustness **{pct(board['overall'])}** ({pct(board['overall_lo'])} to {pct(board['overall_hi'])} at 95%, n={s['scored']}).", "",
           "| playbook | rewrites | still detected | robustness (95% interval) | weakest style |",
           "| --- | --- | --- | --- | --- |"]
    for pb, r in sorted(board["playbooks"].items(), key=lambda kv: kv[1]["score"]):
        out.append(f"| {pb} | {r['n']} | {r['hit']} | {pct(r['score'])} ({pct(r['lo'])} to {pct(r['hi'])}) | {r['weakest']} |")
    out += ["", "## Brittle matches (rewrites Kora missed)", ""]
    any_miss = False
    for pb, r in sorted(board["playbooks"].items(), key=lambda kv: kv[1]["score"]):
        for m in r["misses"]:
            any_miss = True
            out.append(f"- `{pb}`: `{m['text'][:160]}` (matched: {', '.join(m['matched']) or 'nothing'})")
    if not any_miss:
        out.append("None.")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", required=True, type=Path)
    ap.add_argument("--rewrites", nargs="+", required=True)
    ap.add_argument("--filter", required=True)
    ap.add_argument("--gen-meta", nargs="*", default=[])
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    seeds = [json.loads(x) for x in a.seeds.read_text(encoding="utf-8").splitlines() if x.strip()]
    replies = [json.loads(x) for p in a.rewrites for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]
    stats, rows = score(seeds, replies, lambda items: M.match(a.filter, items) if items else {})
    pbs, hit, n = {}, 0, 0
    for pb, r in rows.items():
        lo, hi = wilson(r["hit"], r["n"])
        weakest = "-"
        if r["styles"]:
            si, (h, t) = min(r["styles"].items(), key=lambda kv: kv[1][0] / max(kv[1][1], 1))
            weakest = f"{STYLES[si].split(':')[0][:40]} ({h}/{t})"
        pbs[pb] = {"n": r["n"], "hit": r["hit"], "invalid": r["invalid"], "score": r["hit"] / max(r["n"], 1),
                   "lo": lo, "hi": hi, "weakest": weakest, "misses": r["misses"]}
        hit += r["hit"]
        n += r["n"]
    olo, ohi = wilson(hit, n)
    board = {"overall_lo": olo, "overall_hi": ohi, "run_id": a.run_id, "flynnos_commit": a.flynnos_commit, "stats": stats, "playbooks": pbs,
             "overall": hit / max(n, 1), "models": sorted({r["model"] for r in replies}),
             "gen": [json.loads(Path(p).read_text(encoding="utf-8")) for p in a.gen_meta]}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "scores.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    if n == 0:
        raise SystemExit("no rewrite could be scored")


if __name__ == "__main__":
    main()
