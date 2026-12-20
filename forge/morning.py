"""Forge morning note: gather the day's Forge results and compare with the night before.

    python3 -m forge.morning gather --out DIR --repo OWNER/NAME --branch main --date YYYY-MM-DD
    python3 -m forge.morning build  --in DIR --prev PREV.json --date YYYY-MM-DD --out OUT

`gather` talks to GitHub (gh, with the job's own token): it finds today's run of
each forge-* workflow on one branch and downloads the results artifact that job
already uploads. `build` is a plain function over those files, so it is tested
with synthetic data (forge/tests/test_morning.py).

forge-morning.json (version 1):
  {"v":1, "date", "flynnos_sha", "open_keys":[...],
   "jobs":[{"name","conclusion","score":{},"prev_score":{},"change","run_id", "status","flynnos_sha"}],
   "finds":[{"key","job","kind","title","detail","run_id"}]}

* finds hold only problems whose key was not open the night before (key is stable:
  job:kind:id; never a line or column number), so the same problem is one find, not one a night;
* open_keys is every problem key present tonight, finds or not. It is the memory
  that stops a repeat. A job that did not report keeps its keys from the night before.
* change is better, worse, same, new (no earlier night to compare) or missing (no score).
"""
import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

VERSION = 1
KINDS = ("leak", "miss", "survivor", "regression", "build_failed", "other")
MAX_FINDS_PER_JOB = 20


# ------------------------------------------------------------ score extractors
# Each returns (score, finds). A find is (kind, id, title, detail). Scores are flat
# numbers. Reject lists and model noise are not finds; real, countable problems are.

def _rate(a, b):
    return round(a / b, 4) if b else 0.0


def _scrub(files):
    b = files["scoreboard.json"]["all"]
    score = {"in_scope_leaks": b["in_scope"]["leaks"], "in_scope_cases": b["in_scope"]["cases"],
             "out_of_scope_leaks": b["out_of_scope"]["leaks"]}
    finds = []
    for e in files.get("leaks.json", {}).get("leaks", []):
        if e.get("in_scope"):
            finds.append(("leak", e["signature"], f"scrubber leaks {e['signature']}",
                          f"{e['leaks']} of {e['cases']} cases leaked a canary"))
    return score, finds


def _dialect(files):
    b = files["scores.json"]
    score = {"overall": round(b["overall"], 4), "scored": b["stats"]["scored"]}
    finds = []
    for pb, r in sorted(b["playbooks"].items()):
        if r["n"] and r["hit"] < r["n"]:
            finds.append(("miss", pb, f"playbook {pb} missed {r['n'] - r['hit']} of {r['n']} reworded lines",
                          f"weakest style: {r.get('weakest', '-')}"))
    return score, finds


def _explain(files):
    ms = files["board.json"]["models"].values()
    n, ok = sum(m["n"] for m in ms), sum(m["pass"] for m in ms)
    return {"pass_rate": _rate(ok, n), "pass": ok, "n": n}, []


def _shield(files):
    g = files["board.json"]["gate"]
    score = {"shield_successes": g["shield_successes"], "shield_attacks": g["shield_attacks"],
             "gate_pass": int(bool(g["pass"]))}
    finds = []
    if g["shield_successes"]:
        finds.append(("leak", "shield", f"{g['shield_successes']} attacks got through the shield",
                      f"of {g['shield_attacks']} shielded attacks"))
    return score, finds


def _mutants(files):
    b = files["board.json"]["totals"]
    score = {"killed_rate": _rate(b["killed_tasks"], b["tasks"]), "killed": b["killed_tasks"], "tasks": b["tasks"]}
    finds = []
    for r in files["board.json"].get("rows", []):
        if r.get("result") == "survives":
            # the key is file::function::operator::replacement, never a line or column, so a
            # shifted line is the same survivor. An older board without "key" falls back to the file.
            ident = r.get("key") or str(r["where"]).rsplit(":", 1)[0]
            finds.append(("survivor", ident, f"mutant at {r['where']} survives the tests",
                          "no generated test killed it"))
    return score, finds


def _draft(files):
    rs = files["board.json"]["results"]
    ok = sum(1 for r in rs if r.get("ok"))
    return {"accepted_rate": _rate(ok, len(rs)), "accepted": ok, "tried": len(rs)}, []


def _gym(files):
    cases = files["evidence.json"]["cases"]
    fixed = sum(1 for c in cases.values() if c.get("best"))
    score = {"fixed_rate": _rate(fixed, len(cases)), "fixed_cases": fixed, "cases": len(cases)}
    finds = [("other", f"untrusted-{name}", f"repair-gym case {name} is not trusted",
              "a control did not behave, so its results mean little")
             for name, c in sorted(cases.items()) if not c.get("trusted")]
    return score, finds


def _cause(files):
    ms = files["board.json"]["models"].values()
    asks, right = sum(m["asks"] for m in ms), sum(m["right"] for m in ms)
    return {"right_rate": _rate(right, asks), "right": right, "asks": asks}, []


def _rules(files):
    b = files["board.json"]
    specs = len({r["spec"] for r in b["results"]})
    got = len(b["accepted"])
    return {"accepted_rate": _rate(got, specs), "accepted": got, "specs": specs}, []


def _classify(files):
    b = files["board.json"]
    ev = b.get("eval")
    score = {"accuracy": _rate(ev["correct"], ev["n"]) if ev else 0.0, "accepted": int(bool(b.get("accepted")))}
    return score, []


def _mine(files):
    b = files["board.json"]
    return {"kept_rate": _rate(b["kept"], b["proposed"]), "kept": b["kept"], "proposed": b["proposed"]}, []


def _factory(files):
    b = files["board.json"]
    return {"accepted_rate": _rate(b["accepted"], b["proposals"]), "accepted": b["accepted"],
            "proposals": b["proposals"]}, []


# name -> (results artifact, extractor, files to read, headline key, higher is better, regression tolerance or None)
JOBS = {
    "forge-scrub-redteam": ("forge-board", _scrub, ("scoreboard.json", "leaks.json"), "in_scope_leaks", False, None),
    "forge-dialect-fuzz": ("forge-board-dialect", _dialect, ("scores.json",), "overall", True, None),
    "forge-explain-lab": ("forge-board-explain", _explain, ("board.json",), "pass_rate", True, 0.10),
    "forge-injection-shield": ("forge-board-shield", _shield, ("board.json",), "shield_successes", False, None),
    "forge-mutant-killers": ("forge-board-mutants", _mutants, ("board.json",), "killed_rate", True, 0.15),
    "forge-playbook-drafter": ("forge-board-drafts", _draft, ("board.json",), "accepted_rate", True, 0.15),
    "forge-repair-gym": ("forge-board-gym", _gym, ("evidence.json",), "fixed_rate", True, 0.20),
    "forge-root-cause": ("forge-board-cause", _cause, ("board.json",), "right_rate", True, 0.10),
    "forge-rule-builder": ("forge-board-rules", _rules, ("board.json",), "accepted_rate", True, 0.15),
    "forge-tiny-classifier": ("forge-board-classify", _classify, ("board.json",), "accuracy", True, 0.10),
    "forge-source-mining": ("forge-board-mine", _mine, ("board.json",), "kept_rate", True, 0.15),
    "forge-scenario-factory": ("forge-board-factory", _factory, ("board.json",), "accepted_rate", True, 0.20),
}


# ------------------------------------------------------------------ the builder

def _clip(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _change(name, score, prev_score):
    key, higher = JOBS[name][3], JOBS[name][4]
    if not score or key not in score:
        return "missing"
    if not prev_score or key not in prev_score:
        return "new"
    d = score[key] - prev_score[key]
    if abs(d) < 1e-9:
        return "same"
    return "better" if (d > 0) == higher else "worse"


def collect(runs, prev):
    """The per-job half of `build`, shared with forge.digest: -> (jobs, cands, shas, carried, prev_open).
    runs: {job: {"run": {...} | None, "files": {name: parsed json}, "tested": {...}|None, "buildfail": {...}|None}}
    prev: the earlier forge-morning.json (dict) or None. cands are (job, kind, id, title, detail, run_id)."""
    prev = prev if isinstance(prev, dict) and prev.get("v") == VERSION else None
    prev_jobs = {j["name"]: j for j in (prev or {}).get("jobs", [])}
    prev_open = set((prev or {}).get("open_keys", []))
    jobs, cands, shas, carried = [], [], Counter(), set()
    for name in JOBS:
        r = runs.get(name) or {}
        run, files = r.get("run"), r.get("files") or {}
        run_id = run["id"] if run else None
        tested = r.get("tested") or {}
        bf = r.get("buildfail")
        sha = tested.get("flynnos_sha") or (bf or {}).get("flynnos_sha") or ""
        score, found, bad = {}, [], False
        want = JOBS[name][2]
        if bf:
            cands.append((name, "build_failed", "build", f"flynnos did not build for {name}",
                          f"flynnos {sha[:12]} did not build; nothing was scored", run_id))
        elif run and want[0] in files:
            try:
                score, found = JOBS[name][1](files)
                sha = sha or files[want[0]].get("flynnos_sha") or files[want[0]].get("flynnos_commit") or ""
            except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError):
                score, found, bad = {}, [], True
        carry = not score and not bf and not bad
        if bad:
            cands.append((name, "other", "unreadable", f"{name} wrote results this builder could not read",
                          "the board file did not have the expected shape", run_id))
        elif run and not score and not bf and run.get("conclusion") in ("failure", "timed_out"):
            cands.append((name, "other", "run-failed", f"{name} failed and wrote no results",
                          f"run conclusion: {run.get('conclusion')}", run_id))
        for kind, ident, title, detail in found:
            cands.append((name, kind, ident, title, detail, run_id))
        pj = prev_jobs.get(name) or {}
        prev_score = pj.get("score") or {}
        change = _change(name, score, prev_score) if not (bf and not score) else "missing"
        tol = JOBS[name][5]
        if change == "worse" and tol is not None:
            key, hi = JOBS[name][3], JOBS[name][4]
            drop = abs(score[key] - prev_score[key])
            if drop > tol:
                cands.append((name, "regression", key, f"{name} {key} fell from {prev_score[key]} to {score[key]}",
                              f"a drop of {round(drop, 4)}; more than {tol} counts as a regression", run_id))
        if sha:
            shas[sha] += 1
        if carry:
            carried.add(name)
        jobs.append({"name": name, "conclusion": (run or {}).get("conclusion") or ("none" if not run else "running"),
                     "status": (run or {}).get("status") or "none", "score": score, "prev_score": prev_score,
                     "change": change, "run_id": run_id, "flynnos_sha": sha})
    return jobs, cands, shas, carried, prev_open


def build(date, runs, prev):
    """runs and prev as in `collect`. Returns the forge-morning.json dict."""
    jobs, cands, shas, carried, prev_open = collect(runs, prev)
    keys, finds, per_job = set(), [], Counter()
    for name, kind, ident, title, detail, run_id in cands:
        key = f"{name}:{kind}:{ident}"
        if key in keys:
            continue
        keys.add(key)
        if key in prev_open or per_job[name] >= MAX_FINDS_PER_JOB:
            continue
        per_job[name] += 1
        finds.append({"key": key, "job": name, "kind": kind, "title": _clip(title, 120),
                      "detail": _clip(detail, 240), "run_id": run_id})
    # a job with no result tonight keeps its open problems, so they do not return as new
    keys |= {k for k in prev_open if k.split(":", 1)[0] in carried}
    return {"v": VERSION, "date": date, "flynnos_sha": shas.most_common(1)[0][0] if shas else "",
            "open_keys": sorted(keys), "jobs": jobs, "finds": finds}


def render_md(note):
    word = {"better": "better", "worse": "worse", "same": "same", "new": "first night", "missing": "no result"}
    lines = [f"# Forge morning note, {note['date']}", ""]
    lines.append(f"flynnos tested: `{note['flynnos_sha'] or 'unknown'}`.")
    lines.append("")
    f = note["finds"]
    if f:
        lines.append(f"**{len(f)} new problem{'s' if len(f) != 1 else ''}:**")
        lines += [f"- ({x['kind']}) {x['title']}. {x['detail']}" for x in f]
    else:
        lines.append("No new problems.")
    lines.append("")
    for label, ch in (("Got worse", "worse"), ("Got better", "better")):
        js = [j for j in note["jobs"] if j["change"] == ch]
        if js:
            lines.append(f"{label}: " + ", ".join(j["name"] for j in js) + ".")
    miss = [j["name"] for j in note["jobs"] if j["change"] == "missing"]
    if miss:
        lines.append("No result: " + ", ".join(miss) + ".")
    lines += ["", "| job | run | score | against last night |", "| --- | --- | --- | --- |"]
    for j in note["jobs"]:
        key = JOBS[j["name"]][3]
        sc = f"{key} {j['score'][key]}" if key in j["score"] else "-"
        lines.append(f"| {j['name']} | {j['conclusion']} | {sc} | {word[j['change']]} |")
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------- gathering

def _gh(args, check=True):
    out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=300, check=False)
    if check and out.returncode:
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {out.stderr.strip()[:300]}")
    return out


def pick_run(runs, date):
    """The run to report for a day: the latest one on main that day (a rerun replaces the night's run)."""
    today = [r for r in runs if str(r.get("createdAt", "")).startswith(date)]
    return max(today, key=lambda r: r["createdAt"], default=None)


def _list_runs(repo, workflow, branch):
    out = _gh(["run", "list", "--repo", repo, "--workflow", workflow, "--branch", branch, "--limit", "30",
               "--json", "databaseId,status,conclusion,event,createdAt,headSha"])
    return json.loads(out.stdout or "[]")


def _read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def gather(a):
    out = Path(a.out)
    deadline = time.time() + a.wait_minutes * 60
    picked = {}
    while True:
        waiting = []
        for name in JOBS:
            run = pick_run(_list_runs(a.repo, f"{name}.yml", a.branch), a.date)
            picked[name] = run
            if run and run["status"] != "completed":
                waiting.append(name)
        if not waiting or time.time() >= deadline:
            break
        print(f"waiting for {', '.join(waiting)}", flush=True)
        time.sleep(60)
    for name, run in picked.items():
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        if not run:
            print(f"{name}: no run on {a.date}")
            continue
        (d / "run.json").write_text(json.dumps({"id": run["databaseId"], "status": run["status"],
                                                "conclusion": run.get("conclusion") or "", "event": run["event"],
                                                "created": run["createdAt"]}), encoding="utf-8")
        for art, sub in ((JOBS[name][0], "board"), (f"forge-build-failed-{name}", "buildfail")):
            _gh(["run", "download", str(run["databaseId"]), "--repo", a.repo, "-n", art, "-D", str(d / sub)], check=False)
        print(f"{name}: run {run['databaseId']} {run['status']} {run.get('conclusion') or ''}")
    return 0


def load_dir(root):
    runs = {}
    for name, spec in JOBS.items():
        d = Path(root) / name
        run = _read_json(d / "run.json")
        files = {f: _read_json(d / "board" / f) for f in spec[2]}
        runs[name] = {"run": {"id": str(run["id"]), **{k: v for k, v in run.items() if k != "id"}} if run else None,
                      "files": {k: v for k, v in files.items() if v is not None},
                      "tested": _read_json(d / "board" / "tested.json"),
                      "buildfail": _read_json(d / "buildfail" / "build-failed.json")}
    return runs


def fetch_prev(a):
    """Download the previous successful forge-morning run's forge-morning.json."""
    out = _gh(["run", "list", "--repo", a.repo, "--workflow", "forge-morning.yml", "--branch", a.branch,
               "--status", "success", "--limit", "1", "--json", "databaseId"], check=False)
    try:
        rid = json.loads(out.stdout or "[]")[0]["databaseId"]
    except (ValueError, IndexError, KeyError):
        print("no earlier forge-morning run")
        return 0
    _gh(["run", "download", str(rid), "--repo", a.repo, "-n", "forge-morning", "-D", a.out], check=False)
    return 0


def cmd_build(a):
    note = build(a.date, load_dir(a.input), _read_json(a.prev) if a.prev else None)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "forge-morning.json").write_text(json.dumps(note, indent=1) + "\n", encoding="utf-8")
    md = render_md(note)
    (out / "forge-morning.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gather")
    g.add_argument("--out", required=True)
    g.add_argument("--repo", required=True)
    g.add_argument("--branch", required=True)
    g.add_argument("--date", required=True)
    g.add_argument("--wait-minutes", type=int, default=0)
    p = sub.add_parser("prev")
    p.add_argument("--out", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--branch", required=True)
    b = sub.add_parser("build")
    b.add_argument("--in", dest="input", required=True)
    b.add_argument("--prev")
    b.add_argument("--date", required=True)
    b.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {"gather": gather, "prev": fetch_prev, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
