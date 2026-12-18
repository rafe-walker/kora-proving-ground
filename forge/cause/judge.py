"""The judge of job I: no model grades anything.

    python3 -m forge.cause.judge --picks 'gen/**/picks.jsonl' --run-id 1 --out forge-out

Each cascade has one known cause. Per model: accuracy over all asks, and the majority vote per
cascade (ties go to the lowest line number). Compared with chance (the mean of 1/lines) and with a
plain layer heuristic (the line from the lowest layer: kernel, then metrics, then units, then
containers), by an exact sign test on the cascades where exactly one of the two is right. Where the
model is right and the heuristic is wrong are the links a dependency map may be missing.
"""
import argparse
import glob
import json
import math
import sys
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.cause import cascades as C  # noqa: E402
from forge.cause import prompts as P  # noqa: E402


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def sign_test(wins, losses):
    """Two-sided exact binomial p-value for wins vs losses (ties excluded)."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def score(cascades, rows):
    by_id = {c["id"]: c for c in cascades}
    models = {}
    for r in rows:
        c = by_id.get(r["cascade"])
        if c is None:
            continue
        m = models.setdefault(r["model"], {"asks": 0, "valid": 0, "right": 0, "votes": {}})
        m["asks"] += 1
        pick = P.parse(r["raw"], len(c["lines"]))
        if pick is None:
            continue
        m["valid"] += 1
        m["right"] += pick == c["cause"]
        m["votes"].setdefault(c["id"], Counter())[pick] += 1
    out = {}
    chance = sum(1 / len(c["lines"]) for c in cascades) / len(cascades)
    for name, m in models.items():
        voted = {}
        for cid, cnt in m["votes"].items():
            top = max(cnt.values())
            voted[cid] = min(i for i, n in cnt.items() if n == top)
        model_right = {cid for cid, v in voted.items() if v == by_id[cid]["cause"]}
        heur_right = {c["id"] for c in cascades if C.layer_pick(c) == c["cause"]}
        voted_ids = set(voted)
        wins = sorted((model_right - heur_right) & voted_ids)
        losses = sorted((heur_right - model_right) & voted_ids)
        out[name] = {"asks": m["asks"], "valid": m["valid"], "right": m["right"],
                     "cascades_voted": len(voted), "vote_right": len(model_right),
                     "heuristic_right": len(heur_right & voted_ids), "chance": chance,
                     "only_model": wins, "only_heuristic": losses, "p": sign_test(len(wins), len(losses))}
    return out


def board_md(b):
    out = ["# Forge job I: root-cause picker", "",
           f"Run {b['run_id']}. {b['cascades']} cascades of 4 or 5 lines, one known cause each (synthetic; line order shuffled). "
           f"Chance picks the cause {100 * b['chance']:.0f}% of the time. The layer heuristic (lowest layer wins) is right on "
           f"{b['heuristic_right_all']} of {b['cascades']}.", "",
           "| model | valid replies | per-ask accuracy (95% interval) | majority vote right | layer heuristic right (same cascades) | only the model | only the heuristic | sign test p |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, m in sorted(b["models"].items()):
        lo, hi = wilson(m["right"], m["asks"])
        out.append(f"| {name} | {m['valid']} of {m['asks']} | {m['right']} of {m['asks']} ({100 * lo:.0f}% to {100 * hi:.0f}%) | "
                   f"{m['vote_right']} of {m['cascades_voted']} | {m['heuristic_right']} | {len(m['only_model'])} | "
                   f"{len(m['only_heuristic'])} | {m['p']:.2f} |")
    for name, m in sorted(b["models"].items()):
        if m["only_model"]:
            out += ["", f"{name} found the cause where the layer heuristic did not: " + ", ".join(f"`{x}`" for x in m["only_model"])
                    + " (links a dependency map may be missing)."]
    out += ["", "A model that does not beat the heuristic here costs nothing: Kora keeps its dependency maps."]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--picks", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    cascades = C.load()
    rows = [json.loads(x) for f in sorted(glob.glob(a.picks, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not rows:
        raise SystemExit("no picks")
    board = {"run_id": a.run_id, "cascades": len(cascades), "models": score(cascades, rows),
             "chance": sum(1 / len(c["lines"]) for c in cascades) / len(cascades),
             "heuristic_right_all": sum(1 for c in cascades if C.layer_pick(c) == c["cause"])}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


if __name__ == "__main__":
    sys.exit(main())
