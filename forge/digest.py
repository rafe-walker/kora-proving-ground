"""Forge digest: what the Forge found, across rounds, once per round.

    python3 -m forge.digest build --round round-out/round.json --repo OWNER/NAME --out digest-out

It runs as the last job of every forge-round run. It
  1. downloads the previous digest's state (the artifact `forge-digest` of the newest
     earlier successful round run), and the round artifacts of any rounds since it
     (so a digest that failed once is made up for by the next one);
  2. reads each round's job results with the same extractors the old morning note
     used (forge/morning.py), so what counts as a find has not changed;
  3. merges the rounds into the state: a ring of the last 24 hours of rounds, and for
     each find key how many rounds it was seen in, out of how many rounds its job ran,
     and the first round it was seen in;
  4. writes forge-digest.json (the importer on ARCADE reads it), forge-digest.md,
     forge-daily.md (the once-a-day status text: trends across the day's rounds) and
     forge-digest-state.json (the memory for the next digest).

forge-digest.json (version 2):
  {"v":2, "date", "round_id", "rounds":[round ids covered], "flynnos_sha",
   "jobs":[{"name","conclusion","status","score","prev_score","change","run_id","flynnos_sha"}],
   "finds":[{"key","job","kind","title","detail","run_id","count","of","first_round","last_round","flaky"}],
   "open_keys":[...], "gone":[keys that left the window in this digest],
   "stats":{"rounds_today","rounds_window","median_minutes","failed_jobs":[...]}}

* finds hold every key seen in the last 24 hours, not only new ones, so an importer that
  missed a digest loses nothing; it files a ticket only for a key it has not filed before;
* flaky is true when a key was seen in one round only and its job has run in four or more rounds since
  (a brand-new find is never flaky on its first sight);
* a whole round failing 3 times in a row (every job failed) is a find too, key forge-round:job_failing:rounds;
* a job that fails or times out in 3 rounds in a row becomes a find of kind job_failing
  (one failure is shown in stats, not filed);
* a job that succeeds but scores nothing for 3 rounds in a row is a find of kind no_data (no data is not a regression,
  but it must not stay hidden);
* a headline metric that moves both up and down on one flynnos sha is a find of kind flaky_metric and the job is
  flagged flaky_metric in the digest; a drop on the same sha is never filed as a regression;
* a cargo-mutants shard whose baseline only timed out is its own find at once (kind other, key
  forge-mutant-killers:other:baseline-timeout-shard-N), never build_failed;
* the Forge job failing to write results (run-failed) is not a find on its own, for that reason.
"""
import argparse
import json
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forge import ghcall  # noqa: E402
from forge import morning as M  # noqa: E402

VERSION = 2
WINDOW_HOURS = 24
MAX_HISTORY = 48
FLAKY_MIN_ROUNDS = 4
STREAK = 3
NO_DATA_STREAK = 3
BAD = ("failure", "timed_out", "cancelled", "startup_failure", "dispatch_failed", "never_started")
MAX_FINDS = 100
MAX_CATCH_UP = 10


def _ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _clip(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ------------------------------------------------------------------ one round

def entry_from_round(note, runs, last_score, last_sha=None):
    """One round's result, from its round.json and the loaded job results (morning.load_dir shape).
    last_score: {job: score} of the newest earlier result, for regression and change."""
    ran = {n: r for n, r in runs.items() if note["jobs"].get(n, {}).get("state") == "ran"}
    last_sha = last_sha or {}
    prev = {"v": M.VERSION, "jobs": [{"name": n, "score": s, "flynnos_sha": last_sha.get(n, "")}
                                     for n, s in last_score.items()], "open_keys": []}
    jobs, cands, _shas, _carried, _po = M.collect(ran, prev)
    jobs_out, finds = {}, {}
    for j in jobs:
        n = j["name"]
        rj = note["jobs"].get(n, {})
        if rj.get("state") != "ran":
            jobs_out[n] = {"state": rj.get("state", "none"), "conclusion": rj.get("conclusion", "skipped"),
                           "score": {}, "change": "missing", "run_id": rj.get("run_id"), "flynnos_sha": ""}
            continue
        jobs_out[n] = {"state": "ran", "conclusion": rj.get("conclusion") or j["conclusion"], "score": j["score"],
                       "prev_score": j["prev_score"], "change": j["change"], "run_id": j["run_id"] or rj.get("run_id"), "flynnos_sha": j["flynnos_sha"],
                       "minutes": rj.get("minutes"), "no_data": bool(j.get("no_data"))}
    for name, kind, ident, title, detail, run_id in cands:
        if ident == "run-failed":
            continue  # a failed job is counted by its conclusion; 3 in a row is a find
        if kind == "flaky_metric":
            continue  # judged over the whole window in flaky_metrics(), where a metric moving both ways shows
        finds.setdefault(f"{name}:{kind}:{ident}", {"job": name, "kind": kind, "title": _clip(title, 120),
                                                    "detail": _clip(detail, 240), "run_id": run_id})
    return {"round_id": note["round_id"], "run_id": str(note.get("run_id", "")), "flynnos_sha": note["flynnos_sha"],
            "trigger": note.get("trigger", ""), "seed": note.get("seed"), "started": note["started"],
            "minutes": note.get("minutes"), "stale": bool(note.get("stale")), "fail_streak": int(note.get("fail_streak") or 0), "jobs": jobs_out, "finds": finds}


# ------------------------------------------------------------------ the state

def empty_state():
    return {"v": 1, "history": [], "known": {}, "gone": [], "last_score": {}}


def add_round(state, entry):
    """Merge one round into the state (in place). Rounds older than the window drop out."""
    if any(e["round_id"] == entry["round_id"] for e in state["history"]):
        return state
    state["history"].append(entry)
    state["history"].sort(key=lambda e: e["started"])
    cut = (_ts(entry["started"]) - timedelta(hours=WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    state["history"] = [e for e in state["history"] if e["started"] >= cut][-MAX_HISTORY:]
    for n, j in entry["jobs"].items():
        if j["state"] == "ran" and j["score"]:
            # merged, so a round that scored a key with no data keeps the last real value as the baseline
            state["last_score"][n] = {**state["last_score"].get(n, {}), **j["score"]}
            if j.get("flynnos_sha"):
                state.setdefault("last_sha", {})[n] = j["flynnos_sha"]
    return state


def summarize(state, new_ids):
    """Per-key counts over the window. Updates state['known'] and state['gone'] (in place).
    -> (finds, gone_now)"""
    hist = state["history"]
    seen = {}
    for e in hist:
        for k, f in e["finds"].items():
            seen.setdefault(k, {"f": f, "rounds": [], "job": f["job"]})["rounds"].append(e["round_id"])
            seen[k]["f"] = f  # the newest wording
    finds = []
    for k, s in seen.items():
        ran = [e["round_id"] for e in hist if e["jobs"].get(s["job"], {}).get("state") == "ran"]
        of = len(ran)
        count = len(s["rounds"])
        # flaky is judged only over the rounds AFTER the find first showed up: a brand-new find
        # has none, so it is never flaky on its first sight
        first_at = ran.index(s["rounds"][0]) if s["rounds"][0] in ran else len(ran)
        after = max(0, len(ran) - first_at - 1)
        first = state["known"].get(k, {}).get("first_round") or s["rounds"][0]
        state["known"].setdefault(k, {"first_round": first})
        f = s["f"]
        finds.append({"key": k, "job": f["job"], "kind": f["kind"], "title": f["title"], "detail": f["detail"],
                      "run_id": f["run_id"], "count": count, "of": max(of, count), "first_round": first,
                      "last_round": s["rounds"][-1], "flaky": count == 1 and after >= FLAKY_MIN_ROUNDS})
    gone_now = sorted(k for k in state["known"] if k not in seen)
    for k in gone_now:
        del state["known"][k]
    state["gone"] = [g for g in state["gone"] if g["round_id"] in {e["round_id"] for e in hist}]
    last = hist[-1]["round_id"] if hist else ""
    state["gone"] += [{"key": k, "round_id": last} for k in gone_now]
    finds += failing_jobs(state)
    finds += no_data_jobs(state)
    finds += flaky_metric_finds(state)
    finds.sort(key=lambda f: (-f["count"], f["key"]))
    return finds[:MAX_FINDS], gone_now


def failing_jobs(state):
    """A job that failed or timed out in its last 3 rounds in a row (rounds where it did not run are skipped)."""
    out = []
    names = {n for e in state["history"] for n in e["jobs"]}
    for n in sorted(names):
        streak, last_run = 0, None
        for e in reversed(state["history"]):
            j = e["jobs"].get(n, {})
            if j.get("state") not in ("ran", "never_started"):
                continue
            if j.get("conclusion") in BAD:
                streak += 1
                last_run = last_run or j.get("run_id")
            else:
                break
        if streak >= STREAK:
            h = state["history"]
            out.append({"key": f"{n}:job_failing:streak", "job": n, "kind": "job_failing",
                        "title": f"{n} failed or timed out in {streak} rounds in a row",
                        "detail": f"its last {streak} rounds ended in a failure or a timeout; see the run logs",
                        "run_id": last_run, "count": streak, "of": streak,
                        "first_round": h[-streak]["round_id"] if len(h) >= streak else h[0]["round_id"],
                        "last_round": h[-1]["round_id"], "flaky": False})
    last = state["history"][-1] if state["history"] else {}
    if last.get("fail_streak", 0) >= 3:
        n = last["fail_streak"]
        out.append({"key": "forge-round:job_failing:rounds", "job": "forge-round", "kind": "job_failing",
                    "title": f"{n} Forge rounds failed in a row (every job failed or timed out)",
                    "detail": f"the chain now waits 3 hours between rounds; see the round runs in {last['round_id']}",
                    "run_id": last.get("run_id") or None, "count": n, "of": n,
                    "first_round": state["history"][max(0, len(state["history"]) - n)]["round_id"],
                    "last_round": last["round_id"], "flaky": False})
    return out


def no_data_jobs(state):
    """A job that succeeded but scored nothing (no headline number) in its last 3 ran rounds in a row.
    Without this a job that quietly stops scoring is never surfaced: no data is not a regression."""
    out = []
    h = state["history"]
    for n in M.JOBS:
        key = M.JOBS[n][3]
        streak, last_run = 0, None
        for e in reversed(h):
            j = e["jobs"].get(n, {})
            if j.get("state") != "ran":
                continue
            if j.get("conclusion") in BAD or key in (j.get("score") or {}):
                break
            streak += 1
            last_run = last_run or j.get("run_id")
        if streak >= NO_DATA_STREAK:
            rounds = [e["round_id"] for e in h if e["jobs"].get(n, {}).get("state") == "ran"]
            out.append({"key": f"{n}:no_data:streak", "job": n, "kind": "no_data",
                        "title": f"{n} has scored no data for {streak} rounds",
                        "detail": f"it ran and succeeded but wrote no {key} in its last {streak} rounds; not a regression, but nothing is being measured",
                        "run_id": last_run, "count": streak, "of": streak,
                        "first_round": rounds[-streak], "last_round": rounds[-1], "flaky": False})
    return out


def flaky_metrics(state):
    """{job: (key, sha)} for a headline metric that moved both up and down on one flynnos sha."""
    out = {}
    for n, spec in M.JOBS.items():
        key = spec[3]
        by_sha = {}
        for e in state["history"]:
            j = e["jobs"].get(n, {})
            if j.get("state") == "ran" and j.get("flynnos_sha") and key in (j.get("score") or {}):
                by_sha.setdefault(j["flynnos_sha"], []).append(j["score"][key])
        for sha, vals in by_sha.items():
            steps = [b - a for a, b in zip(vals, vals[1:]) if abs(b - a) > 1e-9]
            if any(d > 0 for d in steps) and any(d < 0 for d in steps):
                out[n] = (key, sha)
    return out


def flaky_metric_finds(state):
    h = state["history"]
    out = []
    for n, (key, sha) in sorted(flaky_metrics(state).items()):
        rounds = [e["round_id"] for e in h if e["jobs"].get(n, {}).get("flynnos_sha") == sha]
        out.append({"key": f"{n}:flaky_metric:{key}", "job": n, "kind": "flaky_metric",
                    "title": f"{n} {key} moves both ways on one flynnos sha",
                    "detail": f"on flynnos {sha[:12]} in {len(rounds)} rounds; the code did not change, so it is noise in the metric, not a regression",
                    "run_id": h[-1]["jobs"].get(n, {}).get("run_id"), "count": len(rounds), "of": len(rounds),
                    "first_round": rounds[0], "last_round": rounds[-1], "flaky": True})
    return out


def stats(state, now):
    hist = state["history"]
    today = now.strftime("%Y-%m-%d")
    mins = [e["minutes"] for e in hist if isinstance(e.get("minutes"), (int, float))]
    latest = hist[-1] if hist else {"jobs": {}}
    failed = sorted(n for n, j in latest["jobs"].items() if j.get("conclusion") in BAD)
    return {"rounds_today": sum(1 for e in hist if e["started"].startswith(today)), "rounds_window": len(hist),
            "median_minutes": round(statistics.median(mins), 1) if mins else None, "failed_jobs": failed}


# ------------------------------------------------------------------ output

def make_digest(state, new_ids, now):
    finds, gone_now = summarize(state, new_ids)
    latest = state["history"][-1]
    jobs = []
    flaky = flaky_metrics(state)
    for n in M.JOBS:
        j = latest["jobs"].get(n)
        if not j:
            continue
        jobs.append({"name": n, "conclusion": j["conclusion"], "status": "completed" if j["state"] == "ran" else j["state"],
                     "score": j["score"], "prev_score": j.get("prev_score") or {},
                     "change": j["change"], "run_id": j["run_id"], "flynnos_sha": j["flynnos_sha"],
                     "flaky_metric": n in flaky, "no_data": bool(j.get("no_data"))})
    return {"v": VERSION, "date": now.strftime("%Y-%m-%d"), "round_id": latest["round_id"],
            "rounds": list(new_ids), "flynnos_sha": latest["flynnos_sha"], "jobs": jobs, "finds": finds,
            "open_keys": sorted({f["key"] for f in finds})[:500], "gone": gone_now, "stats": stats(state, now)}


def render_md(d):
    s = d["stats"]
    lines = [f"# Forge digest, round {d['round_id']}", "",
             f"flynnos tested: `{d['flynnos_sha'] or 'unknown'}`. Rounds today {s['rounds_today']}, "
             f"last 24 h {s['rounds_window']}, median round {s['median_minutes'] if s['median_minutes'] is not None else '-'} min.", ""]
    if s["failed_jobs"]:
        lines += ["Failed or timed out in the latest round: " + ", ".join(s["failed_jobs"]) + ".", ""]
    lines.append(f"{len(d['finds'])} find{'s' if len(d['finds']) != 1 else ''} in the last 24 hours:" if d["finds"] else "No finds in the last 24 hours.")
    for f in d["finds"]:
        flaky = ", flaky" if f["flaky"] else ""
        lines.append(f"- ({f['kind']}) {f['title']}. Seen in {f['count']} of {f['of']} rounds{flaky}; first in {f['first_round']}.")
    fl = [j["name"] for j in d["jobs"] if j.get("flaky_metric")]
    if fl:
        lines += ["", "Flaky metric (moves both ways on one flynnos sha): " + ", ".join(fl) + "."]
    nd = [j["name"] for j in d["jobs"] if j.get("no_data")]
    if nd:
        lines += ["", "No data this round (not a regression): " + ", ".join(nd) + "."]
    if d["gone"]:
        lines += ["", "Gone from the window: " + ", ".join(d["gone"]) + "."]
    return "\n".join(lines) + "\n"


def render_daily(state, d, now):
    hist = state["history"]
    s = d["stats"]
    shas = []
    for e in hist:
        if e["flynnos_sha"][:12] not in shas:
            shas.append(e["flynnos_sha"][:12])
    lines = [f"# Forge daily, {now.strftime('%Y-%m-%d')} (to {now.strftime('%H:%MZ')})", "",
             f"{s['rounds_window']} rounds in the last 24 hours ({s['rounds_today']} today UTC), median round "
             f"{s['median_minutes'] if s['median_minutes'] is not None else '-'} min. flynnos shas tested: "
             + (", ".join(f"`{x}`" for x in shas) or "none") + ".", ""]
    if s["failed_jobs"]:
        lines += ["Failed or timed out in the latest round: " + ", ".join(s["failed_jobs"]) + ".", ""]
    new = [f for f in d["finds"] if f["first_round"] in {e["round_id"] for e in hist}]
    lines.append("New finds: " + ("; ".join(f"{f['title']} ({f['count']} of {f['of']})" for f in new[:20]) if new else "none") + ".")
    lines.append("Gone: " + (", ".join(g["key"] for g in state["gone"]) if state["gone"] else "none") + ".")
    cols = hist[-12:]
    if cols:
        lines += ["", "Headline score per round (oldest first):", "",
                  "| job | " + " | ".join(e["round_id"][-12:] for e in cols) + " |",
                  "| --- | " + " | ".join("---" for _ in cols) + " |"]
        for n, spec in M.JOBS.items():
            key = spec[3]
            cells = []
            for e in cols:
                j = e["jobs"].get(n, {})
                sc = j.get("score") or {}
                cells.append(str(sc[key]) if key in sc else ("fail" if j.get("conclusion") in BAD else "-"))
            lines.append(f"| {n} ({key}) | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ gathering

def _gh(args, check=True):
    out = ghcall.call(["gh", *args])
    if check and out.returncode:
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {out.stderr.strip()[:300]}")
    return out


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fetch_state(repo, own_run, work):
    """-> (state, last round run id). The newest earlier successful round run's forge-digest-state.json."""
    out = _gh(["run", "list", "--repo", repo, "--workflow", "forge-round.yml", "--status", "success", "--limit", "10",
               "--json", "databaseId"], check=False)
    try:
        runs = [r["databaseId"] for r in json.loads(out.stdout or "[]") if str(r["databaseId"]) != str(own_run)]
    except (ValueError, KeyError):
        runs = []
    for rid in runs:
        d = Path(work) / f"state-{rid}"
        _gh(["run", "download", str(rid), "--repo", repo, "-n", "forge-digest", "-D", str(d)], check=False)
        st = _read(d / "forge-digest-state.json")
        if isinstance(st, dict) and st.get("v") == 1 and isinstance(st.get("history"), list):
            st.setdefault("known", {})
            st.setdefault("gone", [])
            st.setdefault("last_score", {})
            return st, rid
    return empty_state(), 0


def missed_rounds(repo, own_run, after_run, state, work):
    """round.json of completed rounds newer than the state's newest, oldest first (a digest that failed once)."""
    out = _gh(["run", "list", "--repo", repo, "--workflow", "forge-round.yml", "--status", "completed", "--limit", "15",
               "--json", "databaseId"], check=False)
    try:
        ids = sorted(r["databaseId"] for r in json.loads(out.stdout or "[]")
                     if r["databaseId"] > after_run and str(r["databaseId"]) != str(own_run))
    except (ValueError, KeyError):
        ids = []
    have = {e["round_id"] for e in state["history"]}
    notes = []
    for rid in ids[-MAX_CATCH_UP:]:
        d = Path(work) / f"round-{rid}"
        _gh(["run", "download", str(rid), "--repo", repo, "-n", "forge-round", "-D", str(d)], check=False)
        n = _read(d / "round.json")
        if isinstance(n, dict) and n.get("round_id") and n["round_id"] not in have:
            notes.append(n)
    return notes


def download_round(note, repo, dest):
    """Each job that ran: its results artifact into dest/<job>/board, in the layout morning.load_dir reads."""
    for name, j in note["jobs"].items():
        if j.get("state") != "ran" or not j.get("run_id") or name not in M.JOBS:
            continue
        d = Path(dest) / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps({"id": j["run_id"], "status": "completed", "conclusion": j.get("conclusion") or "",
                                                "event": "workflow_dispatch", "created": note["started"]}), encoding="utf-8")
        for art, sub in ((M.JOBS[name][0], "board"), (f"forge-build-failed-{name}", "buildfail")):
            _gh(["run", "download", str(j["run_id"]), "--repo", repo, "-n", art, "-D", str(d / sub)], check=False)


def cmd_build(a):
    repo = os.environ.get("GITHUB_REPOSITORY") or a.repo
    own = os.environ.get("GITHUB_RUN_ID", "")
    work = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "forge-digest"
    work.mkdir(parents=True, exist_ok=True)
    state, after = fetch_state(repo, own, work)
    current = json.loads(Path(a.round).read_text(encoding="utf-8"))
    notes = missed_rounds(repo, own, after, state, work) + [current]
    new_ids = []
    for note in notes:
        dest = work / f"boards-{note['round_id']}"
        download_round(note, repo, dest)
        entry = entry_from_round(note, M.load_dir(dest), state["last_score"], state.get("last_sha"))
        add_round(state, entry)
        new_ids.append(note["round_id"])
        print(f"digest: round {note['round_id']} merged")
    now = datetime.now(timezone.utc)
    d = make_digest(state, new_ids, now)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "forge-digest.json").write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    md = render_md(d)
    (out / "forge-digest.md").write_text(md, encoding="utf-8")
    (out / "forge-daily.md").write_text(render_daily(state, d, now), encoding="utf-8")
    (out / "forge-digest-state.json").write_text(json.dumps(state) + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    print(md)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--round", required=True)
    b.add_argument("--repo", default="")
    b.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {"build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
