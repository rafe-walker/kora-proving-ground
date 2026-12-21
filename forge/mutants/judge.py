"""The deterministic judge of Forge job B. No model is in it.

    python3 -m forge.mutants.judge --tasks tasks.jsonl --candidates gen/*/candidates.jsonl \
        --gen-meta gen/*/gen.json --smoke smoke-src --src flynnos-src --work work \
        --target-dir target --mutants-summary mutants-summary.json --run-id 1 --out forge-out

For every reply: extract one #[test] fn, scan it, then the smoke repo's
accept.py decides: the test compiles, passes on the real code five times,
the whole crate suite still passes with it, and it FAILS on the mutant after
going through the mutated function. Only accepted tests are kept. They are
written into a copy of the code as one patch (killers.patch), and the whole
patched crate suites must pass once more before the patch is offered.

Run with no network (forge.mutants workflow: unshare --net). Writes
verdicts.jsonl, killers.json, killers.patch, board.json and board.md.
"""
import argparse
import json
import math
import os
import hashlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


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


def load_smoke(smoke):
    smoke = str(Path(smoke).resolve())
    sys.path.insert(0, smoke)
    sys.path.insert(0, os.path.join(smoke, "v3", "realwork"))
    import accept  # noqa: E402
    from v3.realwork import mutscan  # noqa: E402
    return accept, mutscan


def read_jsonl(paths):
    rows = []
    for p in paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def judge_one(accept, mutscan, rec, raw, work, target_dir, reps, timeout):
    """One verdict dict: stage tells where a reply stopped."""
    ex = mutscan.extract_test(raw)
    if ex.status != "ok":
        return {"accepted": False, "stage": "extract", "reasons": [ex.status] + list(ex.notes), "test": ""}
    hit, name = mutscan.scan_test(ex.source, rec)
    if hit:
        return {"accepted": False, "stage": "scan", "reasons": [f"{hit['rule']}: {hit['detail']}"], "test": ex.source}
    v = accept.accept(rec, ex.source, str(work), reps=reps, timeout=timeout, target_dir=str(target_dir))
    return {"accepted": bool(v["accepted"]), "stage": v["stage"], "status": v["status"], "reach": v.get("reach"),
            "reasons": [str(x)[:300] for x in v["reasons"]][:3], "seconds": v.get("seconds", {}).get("total"),
            "test": ex.source, "test_name": name}


def sh(cmd, cwd, timeout, env=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout,
                       env=dict(os.environ, **(env or {})), check=False)
    return r.returncode, (r.stdout + r.stderr)


def mutant_key(rec):
    """A name for a mutant that survives edits elsewhere in the file: file, function, operator
    and replacement text, never the line or column (the morning note files finds under it)."""
    fn = rec.get("function_name") or rec.get("function_short_name") or "?"
    what = rec.get("mutant_replacement") or rec.get("mutant_genre") or "?"
    what = " ".join(str(what).split())[:80]
    return f"{rec['file'].split('/src/')[-1]}::{fn}::{rec.get('mutant_genre') or '?'}::{what}"


def assemble(accept, killers, recs, work):
    """Write each killing test where its record says. Returns (files written, skipped with reasons)."""
    skipped, written = [], []
    done_modules = set()
    for k in killers:
        rec = recs[k["task"]]
        pl = dict(rec["context"]["placement"])
        src = k["test"]
        name = k.get("test_name") or ""
        if pl["kind"] == "inline":
            host = Path(work) / pl["file"]
            text = host.read_text(encoding="utf-8")
            if name and re.search(r"\bfn\s+" + re.escape(name) + r"\s*\(", text):
                skipped.append({"task": k["task"], "why": f"a fn named {name} already exists in {pl['file']}"})
                continue
            if (pl["file"], pl["module"]) in done_modules:
                pl["existing_module"] = True
            try:
                host.write_text(accept.insert_test(text, pl, src), encoding="utf-8")
            except ValueError as exc:
                skipped.append({"task": k["task"], "why": str(exc)})
                continue
            done_modules.add((pl["file"], pl["module"]))
            written.append(pl["file"])
        else:
            dest = Path(work) / pl["file"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(accept.tests_file_text(rec, src), encoding="utf-8")
            written.append(pl["file"])
    return sorted(set(written)), skipped


def board_md(board):
    t = board["totals"]
    out = ["# Forge job B: mutant killers", "",
           f"Run {board['run_id']}. Code: `{board['flynnos_commit'][:12]}`. Judge: smoke repo accept.py at "
           f"`{board['smoke_commit'][:12]}`. Targets: {', '.join(board['files'])}.", ""]
    ms = board.get("mutants") or {}
    if ms:
        out += [f"cargo-mutants: {ms.get('total', '?')} mutants tried, {ms.get('missed', '?')} survived the current tests, "
                f"{ms.get('picked', '?')} picked for the models.", ""]
    lo, hi = wilson(t["killed_tasks"], t["tasks"])
    out += [f"**{t['killed_tasks']} of {t['tasks']} picked mutants now have a killing test** "
            f"({t['accepted_replies']} of {t['replies']} replies accepted). Killed rate {pct(t['killed_tasks'] / max(t['tasks'], 1))} "
            f"(95% interval {pct(lo)} to {pct(hi)}, n={t['tasks']}). "
            + (f"Seeds are fixed per case: the same code and picks give the same number. Picked set `{board.get('task_set', '?')}`."
               if board.get("fixed_seeds") else "Seeds are fresh each round, so this number moves by chance."), ""]
    out += ["| model | replies | extracted | scanned | accepted | accepted rate (95% interval) |",
            "| --- | --- | --- | --- | --- | --- |"]
    for m, r in board["models"].items():
        lo, hi = wilson(r["accepted"], r["replies"])
        out.append(f"| {m} | {r['replies']} | {r['extracted']} | {r['scanned']} | {r['accepted']} | "
                   f"{pct(r['accepted'] / max(r['replies'], 1))} ({pct(lo)} to {pct(hi)}) |")
    out += ["", "Where replies stopped: " + ", ".join(f"{k} {v}" for k, v in sorted(board["stages"].items())), "",
            "| mutant | file:line | result | by |", "| --- | --- | --- | --- |"]
    for r in board["rows"]:
        out.append(f"| `{r['task']}` | {r['where']} | {r['result']} | {r['by']} |")
    if board.get("patch"):
        p = board["patch"]
        out += ["", f"Patch: {p['tests']} tests in {len(p['files'])} files; combined suites "
                f"{'passed' if p['suites_ok'] else 'FAILED, no patch offered'}."]
        for s in p.get("skipped", []):
            out.append(f"- skipped `{s['task']}`: {s['why']}")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--candidates", nargs="+", required=True)
    ap.add_argument("--gen-meta", nargs="*", default=[])
    ap.add_argument("--smoke", required=True)
    ap.add_argument("--smoke-commit", default="")
    ap.add_argument("--src", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--target-dir", required=True)
    ap.add_argument("--mutants-summary", default=None)
    ap.add_argument("--merge-summary", default=None, help="merge-summary.json: shards that failed are named on the board")
    ap.add_argument("--files", default="")
    ap.add_argument("--flynnos-commit", default="")
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--deadline-minutes", type=float, default=120)
    ap.add_argument("--require-offline", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.require_offline:
        from forge.scrub_redteam.judge import require_offline
        require_offline()
    accept, mutscan = load_smoke(a.smoke)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    recs = {r["id"]: r for r in read_jsonl([a.tasks])}
    cands = read_jsonl(a.candidates)
    work, target = Path(a.work), Path(a.target_dir).resolve()
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(a.src, work, ignore=shutil.ignore_patterns("target"), symlinks=True)
    pkgs = sorted({r["package"] for r in recs.values()})
    for p in pkgs:  # warm the build once so no candidate pays for a cold one
        code, tail = sh(["cargo", "test", "--no-run", "--offline", "--locked", "-p", p], work, 3000,
                        {"CARGO_TARGET_DIR": str(target), "CARGO_NET_OFFLINE": "true"})
        print(f"warm {p}: exit {code}", flush=True)
        if code:
            print(tail[-1500:], flush=True)
            raise SystemExit(f"the baseline of {p} does not build offline")
    t0 = time.monotonic()
    verdicts = []
    seen = set()
    for i, c in enumerate(cands):
        rec = recs.get(c["task"])
        if rec is None:
            continue
        if time.monotonic() - t0 > a.deadline_minutes * 60:
            v = {"accepted": False, "stage": "deadline", "reasons": ["judge deadline"], "test": ""}
        else:
            key = (c["task"], re.sub(r"\s+", " ", c["raw"]))
            if key in seen:
                v = {"accepted": False, "stage": "duplicate", "reasons": ["same reply as an earlier one"], "test": ""}
            else:
                seen.add(key)
                v = judge_one(accept, mutscan, rec, c["raw"], work, target, a.reps, a.timeout)
        v.update({"task": c["task"], "model": c["model"], "sample": c["sample"]})
        verdicts.append(v)
        print(f"judge: {i + 1}/{len(cands)} {c['task']} {c['model']}/{c['sample']}: {v['stage']}"
              f"{' ACCEPTED' if v['accepted'] else ''}", flush=True)
        # accept.py restores its edits; make sure nothing else is left behind
        sh(["git", "checkout", "--", "."], work, 120)
        sh(["git", "clean", "-fdq", "--", "crates"], work, 120)

    with open(out / "verdicts.jsonl", "w", encoding="utf-8") as f:
        for v in verdicts:
            f.write(json.dumps({k: v[k] for k in v if k != "raw"}, ensure_ascii=False) + "\n")

    killers, first = [], {}
    for v in verdicts:
        if v["accepted"] and v["task"] not in first:
            first[v["task"]] = v
            killers.append(v)
    patch = None
    if killers:
        files, skipped = assemble(accept, killers, recs, work)
        suites_ok = True
        for p in sorted({recs[k["task"]]["package"] for k in killers}):
            code, tail = sh(["cargo", "test", "--offline", "--locked", "-p", p], work, 3000,
                            {"CARGO_TARGET_DIR": str(target), "CARGO_NET_OFFLINE": "true"})
            print(f"combined suite {p}: exit {code}", flush=True)
            if code:
                suites_ok = False
                print(tail[-2000:], flush=True)
        sh(["git", "add", "-A", "--", "crates"], work, 120)
        _, diff = sh(["git", "diff", "--cached", "--", "crates"], work, 120)
        patch = {"tests": len(killers) - len(skipped), "files": files, "skipped": skipped, "suites_ok": suites_ok}
        if suites_ok and diff.strip():
            (out / "killers.patch").write_text(diff, encoding="utf-8")
    (out / "killers.json").write_text(json.dumps(
        [{"task": k["task"], "model": k["model"], "sample": k["sample"], "test_name": k.get("test_name"),
          "reach": k.get("reach"), "mutant": recs[k["task"]]["mutant_name"], "test": k["test"]} for k in killers],
        indent=1), encoding="utf-8")

    models, stages = {}, {}
    for v in verdicts:
        m = models.setdefault(v["model"], {"replies": 0, "extracted": 0, "scanned": 0, "accepted": 0})
        m["replies"] += 1
        m["extracted"] += v["stage"] != "extract"
        m["scanned"] += v["stage"] not in ("extract", "scan")
        m["accepted"] += bool(v["accepted"])
        stages[v["stage"]] = stages.get(v["stage"], 0) + 1
    rows = []
    for tid, rec in recs.items():
        k = first.get(tid)
        rows.append({"task": tid, "where": f"{rec['file'].split('/src/')[-1]}:{rec['line']}",
                     "key": mutant_key(rec),
                     "result": "killed" if k else "survives", "by": f"{k['model']}/{k['sample']}" if k else ""})
    summary = {}
    if a.mutants_summary and Path(a.mutants_summary).is_file():
        summary = json.loads(Path(a.mutants_summary).read_text(encoding="utf-8"))
    shard_problems = []
    if a.merge_summary and Path(a.merge_summary).is_file():
        ms = json.loads(Path(a.merge_summary).read_text(encoding="utf-8"))
        shard_problems = [{"shard": s["shard"], "status": s["status"]} for s in ms.get("shards", [])
                          if s.get("status") not in ("ok", "partial")]
    # FT-1327: the same sha and mutant set must give the same picks; a different fingerprint on one sha
    # says the set moved (a partial or failed shard, a timeout), which is the first thing to look at.
    task_set = hashlib.sha256("\n".join(sorted(r["key"] for r in rows)).encode("utf-8")).hexdigest()[:12]
    gens = [json.loads(Path(p).read_text(encoding="utf-8")) for p in a.gen_meta]
    board = {"fixed_seeds": bool(gens) and all(g.get("fixed_seeds") for g in gens), "task_set": task_set,
             "shard_problems": shard_problems, "run_id": a.run_id, "flynnos_commit": a.flynnos_commit, "smoke_commit": a.smoke_commit,
             "files": [x for x in a.files.split(",") if x], "mutants": summary, "models": models, "stages": stages,
             "rows": rows, "patch": patch,
             "totals": {"tasks": len(recs), "killed_tasks": len(first), "replies": len(verdicts),
                        "accepted_replies": sum(1 for v in verdicts if v["accepted"])},
             "gen": gens}
    (out / "board.json").write_text(json.dumps(board, indent=1), encoding="utf-8")
    (out / "board.md").write_text(board_md(board), encoding="utf-8")
    print(board_md(board))


if __name__ == "__main__":
    main()
