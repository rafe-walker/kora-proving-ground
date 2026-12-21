"""The judge of job E: no model, only kora-core.

    python3 -m forge.draft.judge --prep prep-in --drafts 'gen/**/drafts.jsonl' --filter forge-draft \
        --run-id 1 --flynnos-commit SHA --out forge-out

A draft is accepted only if kora-core's own loader takes it (so every action is
on the allowlist and every check is on the list), it is warn-only, it is a new
id, it matches at least one line of the scenario it was written for, and it
matches NO line of any other scenario or of any noise scenario. Per target the
best accepted draft wins. The corpus is the detection lines of the Proving
Ground scenarios (see corpus.py).
"""
import argparse
import glob
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.draft import corpus as C  # noqa: E402
from forge.draft import prep as PR  # noqa: E402
from forge.draft import prompts as P  # noqa: E402
from forge import stats as ST  # noqa: E402

ID_OK = re.compile(r"[a-z][a-z0-9_]{2,40}")


def score(result, scn, line_owner):
    """Pure scoring of one replay result. Returns a dict with 'ok' and the reasons."""
    if not result.get("loaded"):
        return {"ok": False, "stage": "load", "why": str(result.get("error", "did not load"))[:200]}
    if result.get("mode") != "Warn":
        return {"ok": False, "stage": "mode", "why": f"mode is {result.get('mode')}, a draft must be warn-only"}
    new = result.get("playbook", "")
    if not ID_OK.fullmatch(new):
        return {"ok": False, "stage": "id", "why": "the id must be lowercase letters, digits and underscores"}
    hits = [ln["id"] for ln in scn["lines"] if new in result["matches"].get(ln["id"], [])]
    off = sorted(lid for lid, pbs in result["matches"].items() if new in pbs and line_owner.get(lid) != scn["sid"])
    r = {"playbook": new, "hit": len(hits), "lines": len(scn["lines"]), "false_alarms": off[:10],
         "false_count": len(off), "verbs": result.get("verbs", [])}
    if not hits:
        return {**r, "ok": False, "stage": "target", "why": "it matches none of the scenario's lines"}
    if off:
        return {**r, "ok": False, "stage": "false_alarm", "why": f"it also matches {len(off)} lines of other scenarios"}
    return {**r, "ok": True, "stage": "accepted", "why": ""}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prep", required=True, type=Path)
    ap.add_argument("--drafts", required=True, help="glob of drafts.jsonl files")
    ap.add_argument("--filter", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    corpus = json.loads((a.prep / "corpus.json").read_text(encoding="utf-8"))
    targets = {t["sid"]: t for t in json.loads((a.prep / "targets.json").read_text(encoding="utf-8"))}
    lines = C.all_lines(corpus)
    line_owner = {ln["id"]: s["sid"] for s in corpus for ln in s["lines"]}
    rows = [json.loads(x) for f in sorted(glob.glob(a.drafts, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    seen, reqs, meta = set(), [], {}
    results = []
    for i, r in enumerate(rows):
        text = P.extract(r["raw"])
        key = (r["sid"], text)
        if r["sid"] not in targets:
            continue
        if not text:
            results.append({"sid": r["sid"], "model": r["model"], "ok": False, "stage": "text", "why": "no playbook text"})
            continue
        if key in seen:
            continue
        seen.add(key)
        rid = f"d{i}"
        reqs.append({"op": "replay", "id": rid, "draft": text, "lines": lines})
        meta[rid] = (r, text)
    answers = {x["id"]: x for x in PR.ask(a.filter, reqs)} if reqs else {}
    for rid, (r, text) in meta.items():
        res = score(answers.get(rid, {"loaded": False, "error": "no answer"}), targets[r["sid"]], line_owner)
        results.append({"sid": r["sid"], "model": r["model"], "text": text, **res})
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "accepted").mkdir(exist_ok=True)
    winners, used = {}, set()
    for sid in targets:
        ok = [x for x in results if x["sid"] == sid and x["ok"] and x["playbook"] not in used]
        if ok:
            best = max(ok, key=lambda x: (x["hit"] / max(1, x["lines"]), -len(x["text"])))
            winners[sid] = best
            used.add(best["playbook"])
            (a.out / "accepted" / f"{best['playbook']}.toml").write_text(
                f"# Drafted by Forge job E (run {a.run_id}) for scenario {sid}. Warn-only; a person reviews it.\n"
                + best["text"] + "\n", encoding="utf-8")
    board = {"run_id": a.run_id, "flynnos_commit": a.flynnos_commit, "corpus": {"scenarios": len(corpus), "lines": len(lines)},
             "targets": [{"sid": s, "title": t["title"], "expected": t["playbook"]} for s, t in targets.items()],
             "results": [{k: v for k, v in x.items() if k != "text"} for x in results],
             "accepted": {s: {"playbook": w["playbook"], "model": w["model"], "hit": w["hit"], "lines": w["lines"],
                              "verbs": w["verbs"]} for s, w in winners.items()}}
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))
    return 0


def board_md(b):
    n = len(b["results"])
    acc = sum(1 for r in b["results"] if r["ok"])
    out = ["# Forge job E: playbook drafter", "",
           f"Run {b['run_id']}. kora-core `{b['flynnos_commit'][:12]}`. Replay corpus: {b['corpus']['lines']} detection lines "
           f"of {b['corpus']['scenarios']} Proving Ground scenarios (fragments, a screen and not a bundle replay).", "",
           f"**{len(b['accepted'])} of {len(b['targets'])} targets** got an accepted draft ({acc} of {n} drafts passed: {ST.text((acc, n))}, the headline rate with its 95% interval). "
           "Accepted means: kora-core loaded it, warn-only, matches its own scenario, and matches no line of any other scenario or noise.", "",
           "| scenario | the starter pack missed it | drafts | accepted draft |", "| --- | --- | --- | --- |"]
    for t in b["targets"]:
        rs = [r for r in b["results"] if r["sid"] == t["sid"]]
        w = b["accepted"].get(t["sid"])
        out.append(f"| `{t['sid']}` | yes | {len(rs)} | " + (f"`{w['playbook']}` by {w['model']}, {w['hit']}/{w['lines']} lines" if w else "none") + " |")
    why = {}
    for r in b["results"]:
        if not r["ok"]:
            k = f"{r['stage']}: {r['why'][:80]}"
            why[k] = why.get(k, 0) + 1
    if why:
        out += ["", "Why drafts fell out:"] + [f"- {n} x {k}" for k, n in sorted(why.items(), key=lambda kv: -kv[1])[:8]]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
