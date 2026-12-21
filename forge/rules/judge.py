"""The judge of job J: no model, only the regex engine the scrubber runs on.

    python3 -m forge.rules.judge --proposals 'gen/**/proposals.jsonl' --filter forge-rules \
        --run-id 1 --flynnos-commit SHA --out forge-out

A parser proposal is accepted when it compiles within the size limit, every labelled example
matches and gives exactly the wanted group values, no line of another format matches, and a
timing fuzz (64 KiB lines of repeats, near-matches and long runs) stays under the budget.
A scrubber rule (applied after kora-core's scrubber) is accepted when it compiles, hides the
secret in every example without cutting the line to under half, changes none of the spec's
benign lines and none of job A's clean corpus, and passes the same timing fuzz.
Per spec the shortest accepted pattern wins.
"""
import argparse
import glob
import json
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.rules import prompts as P  # noqa: E402
from forge.rules import specs as S  # noqa: E402
from forge import stats as ST  # noqa: E402

PINS = json.loads((Path(__file__).resolve().parent / "pins.json").read_text(encoding="utf-8"))


def ask_filter(filter_bin, reqs):
    r = subprocess.run([str(filter_bin)], input="".join(json.dumps(x) + "\n" for x in reqs), capture_output=True,
                       text=True, errors="replace", timeout=900, check=False)
    if r.returncode:
        raise RuntimeError(f"forge-rules exited {r.returncode}: {r.stderr[-300:]}")
    return {x.get("id"): x for x in (json.loads(y) for y in r.stdout.splitlines() if y.strip())}


def request(rid, spec, pattern, replacement, benign):
    base = {"id": rid, "pattern": pattern, "fuzz_ms": PINS["fuzz_ms"], "size_limit": PINS["size_limit_bytes"],
            "examples": spec["examples"]}
    if spec["kind"] == "parser":
        return {**base, "op": "parse", "groups": spec["groups"], "negatives": spec["negatives"]}
    return {**base, "op": "rule", "replacement": replacement, "benign": list(spec["benign"]) + benign}


def score(spec, res):
    """Pure scoring of one filter answer -> {"ok", "stage", "why"}."""
    if not res.get("compiled"):
        return {"ok": False, "stage": "compile", "why": str(res.get("error", "did not compile"))[:160]}
    bad = [e["why"] for e in res.get("examples", []) if not e.get("ok")]
    if bad:
        return {"ok": False, "stage": "examples", "why": f"{len(bad)} of {len(res['examples'])} examples fail: {bad[0]}"[:160]}
    if spec["kind"] == "parser" and res.get("negatives_matched"):
        return {"ok": False, "stage": "negatives", "why": f"{res['negatives_matched']} lines of other formats match"}
    if spec["kind"] == "scrub" and res.get("benign_changed"):
        return {"ok": False, "stage": "benign", "why": f"it changes {res['benign_changed']} clean lines"}
    fz = res.get("fuzz", {})
    if not fz.get("ok"):
        return {"ok": False, "stage": "fuzz", "why": f"worst case {fz.get('worst_ms')} ms is over the budget"}
    return {"ok": True, "stage": "accepted", "why": "", "worst_ms": fz.get("worst_ms"),
            "already_hidden": sum(1 for e in res["examples"] if e.get("already_hidden"))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proposals", required=True)
    ap.add_argument("--filter", required=True)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    specs = S.load()
    benign = S.benign_corpus()
    rows = [json.loads(x) for f in sorted(glob.glob(a.proposals, recursive=True))
            for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    reqs, meta, results, seen = [], {}, [], set()
    for i, r in enumerate(rows):
        spec = specs.get(r["spec"])
        if spec is None:
            continue
        pat, rep = P.extract(r["raw"])
        if pat is None:
            results.append({"spec": r["spec"], "model": r["model"], "ok": False, "stage": "reply", "why": "no usable JSON"})
            continue
        if (r["spec"], pat, rep) in seen:
            continue
        seen.add((r["spec"], pat, rep))
        rid = f"p{i}"
        reqs.append(request(rid, spec, pat, rep, benign))
        meta[rid] = (r, pat, rep)
    answers = ask_filter(a.filter, reqs) if reqs else {}
    for rid, (r, pat, rep) in meta.items():
        sc = score(specs[r["spec"]], answers.get(rid, {"compiled": False, "error": "no answer"}))
        results.append({"spec": r["spec"], "model": r["model"], "pattern": pat, "replacement": rep, **sc})
    winners = {}
    for sid, spec in specs.items():
        ok = [x for x in results if x["spec"] == sid and x["ok"]]
        if ok:
            winners[sid] = min(ok, key=lambda x: len(x["pattern"]))
    a.out.mkdir(parents=True, exist_ok=True)
    board = {"run_id": a.run_id, "flynnos_commit": a.flynnos_commit, "benign_lines": len(benign),
             "specs": {sid: {"kind": s["kind"], "about": s["about"]} for sid, s in specs.items()
                       if any(x["spec"] == sid for x in results)},
             "results": [{k: v for k, v in x.items() if k not in ("pattern", "replacement") or x["ok"]} for x in results],
             "accepted": {s: {k: w[k] for k in ("model", "pattern", "replacement", "worst_ms", "already_hidden")}
                          for s, w in winners.items()}}
    (a.out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (a.out / "board.md").write_text(board_md(board), encoding="utf-8")
    (a.out / "rules.toml").write_text(rules_toml(board, specs), encoding="utf-8")
    print(board_md(board))
    return 0


def rules_toml(b, specs):
    out = [f"# Forge job J, run {b['run_id']}. Rules proven against labelled examples and a timing fuzz; a person reviews them.", ""]
    for sid, w in b["accepted"].items():
        out += [f"[[{'parser' if specs[sid]['kind'] == 'parser' else 'scrub_rule'}]]", f"id = {json.dumps(sid)}",
                f"pattern = {json.dumps(w['pattern'])}"]
        if specs[sid]["kind"] == "scrub":
            out.append(f"replacement = {json.dumps(w['replacement'])}")
        out += [f"model = {json.dumps(w['model'])}", ""]
    return "\n".join(out)


def board_md(b):
    acc = len(b["accepted"])
    out = ["# Forge job J: parser and scrubber-rule builder", "",
           f"Run {b['run_id']}. Engine: the regex crate kora-core's scrubber runs on, `{b['flynnos_commit'][:12]}`. "
           f"Clean corpus a rule must not touch: {b['benign_lines']} lines from job A plus each spec's own.", "",
           f"**{acc} of {len(b['specs'])} specs** got an accepted rule. Of {len(b['results'])} proposals "
           f"{sum(1 for r in b['results'] if r['ok'])} passed: {ST.text((sum(1 for r in b['results'] if r['ok']), len(b['results'])))} "
           "(the headline rate, 95% interval).", "",
           "| spec | kind | proposals | accepted | shortest accepted pattern |", "| --- | --- | --- | --- | --- |"]
    for sid, s in b["specs"].items():
        rs = [r for r in b["results"] if r["spec"] == sid]
        w = b["accepted"].get(sid)
        pat = f"`{w['pattern'][:70]}` by {w['model']}" if w else "none"
        out.append(f"| `{sid}` | {s['kind']} | {len(rs)} | {sum(1 for r in rs if r['ok'])} | {pat} |")
    why = {}
    for r in b["results"]:
        if not r["ok"]:
            k = f"{r['stage']}: {r['why'][:70]}"
            why[k] = why.get(k, 0) + 1
    if why:
        out += ["", "Why proposals fell out:"] + [f"- {n} x {k}" for k, n in sorted(why.items(), key=lambda kv: -kv[1])[:8]]
    hid = [(s, w["already_hidden"]) for s, w in b["accepted"].items() if w.get("already_hidden")]
    if hid:
        out += ["", "Note: kora-core's scrubber already hid some of these examples before the rule: "
                + ", ".join(f"{s} ({n})" for s, n in hid)]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    sys.exit(main())
