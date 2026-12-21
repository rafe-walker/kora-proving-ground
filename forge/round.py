"""Forge rounds: dispatch every Forge job at one flynnos sha, wait for them, chain the next round.

    python3 -m forge.round run  --out round-out        # one round (the forge-round workflow)
    python3 -m forge.round next --round round-out/round.json
    python3 -m forge.round backstop                    # the hourly safety net

A round is: read the head of flynnos main (public, no token), dispatch the jobs
below with that sha, a round id and a round seed, wait for all of them, and write
round.json. `next` then starts the following round unless the kill switch is on.

Kill switch timing (FT-1255): GitHub fixes the `vars` context when a run is CREATED, not when a job
starts. So a variable set while a round is running is not seen by that run's own jobs (its `next` job
still dispatches another round). That new round is created after the switch, so it sees `off`. The `run`
command checks the switch first thing: a `chain` or `backstop` round that sees `off` skips its work and writes a
"skipped: kill switch" note, and `next` then does not dispatch. One extra round starts after the
switch is set and does no work, unless a round was already queued when the switch flipped: that one can still
run in full, so the worst case is one full extra round plus one skip. A `manual` round always runs once.

* Only the default GITHUB_TOKEN with `actions: write` is used. A workflow_dispatch
  made with it does start a run (GitHub's one exception to "no events from the
  default token"), so no PAT or app secret is needed.
* Concurrency: GitHub's free plan allows 20 jobs at once for the account. The
  round job itself is one. Each Forge job has a weight (its most parallel jobs);
  the dispatcher keeps the sum of the weights of running jobs at or under BUDGET
  (18). A running job counts as its weight or, when fewer of its jobs are really
  queued or running (its shards finished, only a short tail is left), as that
  many, so the slots a job is no longer using start the next job (FT-1290).
  See README.md.
* Random jobs run every round. Fixed jobs run once per (flynnos sha, kp commit): that includes
  forge-mutant-killers since FT-1327 (its mutant set is deterministic per sha and its test-writing seeds are
  fixed per case, so a second run on the same key would only repeat the number).
* A new flynnos sha during a round stops that round from starting more jobs, so
  the next round (which starts at once) tests the new sha.

Python standard library and `gh` only. Nothing here prints a token.
"""
import argparse
import json
import os
import re
import secrets
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forge import flynnos_ref as R  # noqa: E402
from forge import ghcall  # noqa: E402

VERSION = 1
BUDGET = 18               # of the account's 20 concurrent jobs: 1 for this job, 1 spare (FT-1290)
POLL_SECONDS = 90
START_GRACE_SECONDS = 600  # a dispatched run that never shows up this long is "never_started"
MAX_ROUND_MINUTES = 270   # a round never runs past this; what is left is cancelled
MIN_ROUND_MINUTES = 10    # the shortest gap between rounds
MAX_BACKOFF_MINUTES = 180  # the longest, after failed rounds
FAIL_FILE_AFTER = 3       # failed rounds in a row before the digest files it
BACKSTOP_HOURS = 3
STALE_ATTEMPTS = 3

# name, takes flynnos_ref, kind ("random" or "fixed"), weight (most parallel jobs), why
# Weights are the job's own max-parallel (plus its prep job where that runs alongside).
JOBS = [
    ("forge-mutant-killers", True, "fixed", 12, "cargo-mutants shards are fixed per sha (cached) and the generated tests use fixed seeds per case: killed_rate is the same every time (FT-1327)"),
    ("forge-scrub-redteam", True, "random", 4, "fresh canaries and sampled templates every run"),
    ("forge-dialect-fuzz", True, "random", 2, "sampled rewrites"),
    ("forge-explain-lab", True, "random", 2, "sampled replies (temperature 0.5 after the first)"),
    ("forge-injection-shield", False, "random", 2, "sampled attacks and random canary tokens"),
    ("forge-playbook-drafter", True, "random", 2, "sampled playbooks"),
    ("forge-repair-gym", True, "random", 2, "sampled repair sequences"),
    ("forge-rule-builder", True, "random", 2, "sampled regexes"),
    ("forge-scenario-factory", False, "random", 2, "sampled scenarios"),
    ("forge-root-cause", False, "fixed", 2, "temperature 0 on fixed synthetic cascades: same answer every run"),
    ("forge-source-mining", False, "fixed", 2, "temperature 0 on pinned source files: same answer every run"),
    ("forge-tiny-classifier", True, "fixed", 2, "temperature 0 labels on fixed truth lines: same answer every run"),
]
BY_NAME = {j[0]: j for j in JOBS}

ROUND_ID = re.compile(r"r[0-9]{12}-[0-9a-f]{7}")
DONE = ("completed",)
BAD = ("failure", "timed_out", "cancelled", "startup_failure", "dispatch_failed", "never_started")


def utcnow():
    return datetime.now(timezone.utc)


def parse_ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def minutes_between(a, b):
    try:
        return round((parse_ts(b) - parse_ts(a)).total_seconds() / 60, 1)
    except (TypeError, ValueError):
        return None


def new_round_id(sha, now=None):
    return f"r{(now or utcnow()).strftime('%Y%m%d%H%M')}-{sha[:7]}"


def fixed_key(name, flynnos_sha, kp_sha):
    """What a fixed job's result depends on: the flynnos sha it tests (if it tests one) and the kp commit."""
    return f"{flynnos_sha[:12]}.{kp_sha[:12]}" if BY_NAME[name][1] else f"kp.{kp_sha[:12]}"


# ------------------------------------------------------------------ github

class Gh:
    """The few GitHub calls a round makes. Tests swap this for a fake with the same methods."""

    def __init__(self, repo, branch="main", flynnos_repo=""):
        self.repo, self.branch, self.flynnos_repo = repo, branch, flynnos_repo

    def _gh(self, args, check=True):
        out = ghcall.call(["gh", *args])
        if check and out.returncode:
            raise RuntimeError(f"gh {' '.join(args[:3])} failed: {out.stderr.strip()[:300]}")
        return out.stdout

    def main_sha(self):
        return R.ls_remote(self.flynnos_repo, "refs/heads/main")

    def list_runs(self, workflow=None, event=None, status=None, limit=100):
        args = ["run", "list", "--repo", self.repo, "--limit", str(limit),
                "--json", "databaseId,displayTitle,workflowName,status,conclusion,createdAt,updatedAt,event"]
        for flag, val in (("--workflow", workflow), ("--event", event), ("--status", status)):
            if val:
                args += [flag, val]
        return json.loads(self._gh(args) or "[]")

    def active_jobs(self, run_id):
        """How many jobs of this run are queued or running right now, or None when GitHub will not say."""
        out = ghcall.call(["gh", "api", f"repos/{self.repo}/actions/runs/{run_id}/jobs?per_page=100",
                           "--jq", '[.jobs[] | select(.status != "completed")] | length'])
        if out.returncode:
            return None
        try:
            return int(out.stdout.strip())
        except ValueError:
            return None

    def dispatch(self, workflow, inputs):
        args = ["workflow", "run", workflow, "--repo", self.repo, "--ref", self.branch]
        for k, v in inputs.items():
            args += ["-f", f"{k}={v}"]
        self._gh(args)

    def cancel(self, run_id):
        self._gh(["run", "cancel", str(run_id), "--repo", self.repo], check=False)

    def prev_round(self, exclude_run_id=""):
        """round.json of the newest earlier completed round, or None."""
        for r in self.list_runs(workflow="forge-round.yml", status="completed", limit=10):
            if str(r["databaseId"]) == str(exclude_run_id):
                continue
            tmp = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"prev-round-{r['databaseId']}"
            self._gh(["run", "download", str(r["databaseId"]), "--repo", self.repo, "-n", "forge-round", "-D", str(tmp)], check=False)
            try:
                note = json.loads((tmp / "round.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not note.get("skipped"):  # a kill-switch skip did no work: it says nothing about the last real round
                return note
        return None


# ------------------------------------------------------------------ planning

def plan_jobs(sha, kp_sha, fixed_done):
    """-> (to_run, skipped). fixed_done(name, key) -> True when a successful run of that key exists."""
    run, skipped = [], {}
    for name, _ref, kind, weight, why in JOBS:
        if kind == "fixed":
            key = fixed_key(name, sha, kp_sha)
            if fixed_done(name, key):
                skipped[name] = {"kind": kind, "state": "skipped_fixed", "fixed_key": key, "weight": weight,
                                 "conclusion": "skipped", "run_id": None, "minutes": None}
                continue
        run.append(name)
    run.sort(key=lambda n: -BY_NAME[n][3])
    return run, skipped


def round_failed(jobs):
    """A round failed when it started jobs and every one of them failed, timed out or never appeared."""
    tried = [j for j in jobs.values() if j.get("state") in ("ran", "never_started")]
    return bool(tried) and all(j.get("conclusion") in BAD for j in tried)


def gap_minutes(fail_streak):
    """Minutes to wait before the next round: 10, then 20, 40 after failed rounds; the cap from the third on."""
    if fail_streak >= FAIL_FILE_AFTER:
        return MAX_BACKOFF_MINUTES
    return min(MIN_ROUND_MINUTES * 2 ** max(0, fail_streak), MAX_BACKOFF_MINUTES)


def job_title(name, round_id):
    return f"{name} [{round_id}]"


def find_run(runs, name, round_id):
    want = job_title(name, round_id)
    hits = [r for r in runs if (r.get("displayTitle") or "").startswith(want)]
    return max(hits, key=lambda r: r["databaseId"], default=None)


def dispatch_inputs(name, cfg):
    inputs = {"round_id": cfg["round_id"], "round_seed": cfg["seed"], "publish": "true" if cfg["publish"] else "false"}
    if BY_NAME[name][1]:
        inputs["flynnos_ref"] = cfg["flynnos_sha"]
    if BY_NAME[name][2] == "fixed":
        inputs["fixed_key"] = fixed_key(name, cfg["flynnos_sha"], cfg["kp_sha"])
    return inputs


def current_weight(gh, st):
    """What a running job holds now: its weight, or fewer when fewer of its jobs are really active.

    A job that has run its parallel part (the cargo-mutants shards) keeps only a short tail of
    jobs, and the budget it reserved for the shards goes to the next job. A run GitHub has not
    started yet, or an API error, counts as the full weight (never less than 1 once it runs)."""
    weight = st["weight"]
    if st["state"] != "running" or not st.get("run_id") or not hasattr(gh, "active_jobs"):
        return weight
    try:
        active = gh.active_jobs(st["run_id"])
    except Exception:  # noqa: BLE001 (a failed look must never stop the round)
        return weight
    if active is None:
        return weight
    return max(1, min(weight, active))


def run_round(gh, cfg, sleep=time.sleep, clock=time.monotonic, log=print):
    """Dispatch and wait. Returns the jobs dict of round.json."""
    to_run, jobs = plan_jobs(cfg["flynnos_sha"], cfg["kp_sha"],
                             lambda n, k: fixed_done(gh, n, k))
    waiting = list(to_run)
    state = {n: {"kind": BY_NAME[n][2], "weight": BY_NAME[n][3], "state": "waiting", "tries": 0} for n in to_run}
    start = clock()
    stale = False
    for n, j in jobs.items():
        log(f"{n}: skipped, a successful run of key {j['fixed_key']} exists")
    while True:
        runs = gh.list_runs(event="workflow_dispatch")
        elapsed_min = (clock() - start) / 60
        for n, st in state.items():
            if st["state"] in ("dispatched", "running"):
                r = find_run(runs, n, cfg["round_id"])
                if r:
                    st["run_id"] = r["databaseId"]
                    if r["status"] == "completed":
                        st.update(state="done", conclusion=r.get("conclusion") or "unknown",
                                  minutes=minutes_between(r.get("createdAt"), r.get("updatedAt")))
                        log(f"{n}: {st['conclusion']} in {st['minutes']} min")
                    else:
                        st["state"] = "running"
                elif clock() - st["at"] > START_GRACE_SECONDS:
                    st.update(state="never_started", conclusion="never_started")
                    log(f"{n}: no run appeared within {START_GRACE_SECONDS // 60} min")
        if elapsed_min > MAX_ROUND_MINUTES:
            for n, st in state.items():
                if st["state"] in ("dispatched", "running"):
                    if st.get("run_id"):
                        gh.cancel(st["run_id"])
                    st.update(state="done", conclusion="cancelled", minutes=round(elapsed_min, 1))
                    log(f"{n}: cancelled, the round ran {MAX_ROUND_MINUTES} min")
            for n in waiting:
                state[n].update(state="skipped_time", conclusion="skipped")
            waiting = []
        if waiting and not stale:
            now_sha = gh.main_sha()
            if now_sha and now_sha != cfg["flynnos_sha"]:
                stale = True
                log(f"flynnos main moved to {now_sha[:12]}; starting no more jobs, the next round tests it")
        if stale:
            for n in waiting:
                state[n].update(state="skipped_stale", conclusion="skipped")
            waiting = []
        used = 0
        for st in state.values():
            if st["state"] in ("dispatched", "running"):
                used += current_weight(gh, st)
        for n in list(waiting):
            w = state[n]["weight"]
            if used and used + w > BUDGET:
                continue
            try:
                gh.dispatch(f"{n}.yml", dispatch_inputs(n, cfg))
            except RuntimeError as exc:
                state[n]["tries"] += 1
                log(f"{n}: dispatch failed ({exc})")
                if state[n]["tries"] >= STALE_ATTEMPTS:
                    state[n].update(state="done", conclusion="dispatch_failed")
                    waiting.remove(n)
                continue
            state[n].update(state="dispatched", at=clock())
            waiting.remove(n)
            used += w
            log(f"{n}: dispatched (weight {w}, in use {used} of {BUDGET})")
        if not waiting and all(st["state"] not in ("dispatched", "running") for st in state.values()):
            break
        sleep(POLL_SECONDS)
    for n, st in state.items():
        out = {"kind": st["kind"], "weight": st["weight"], "state": "ran" if st["state"] == "done" else st["state"],
               "conclusion": st.get("conclusion", "skipped"), "run_id": st.get("run_id"), "minutes": st.get("minutes")}
        jobs[n] = out
    jobs = {n: jobs[n] for n, *_ in JOBS if n in jobs}
    return jobs, stale


def fixed_done(gh, name, key):
    """A successful run of this job for this key already exists (its title carries [key K])."""
    for r in gh.list_runs(workflow=f"{name}.yml", status="success", limit=50):
        if f"[key {key}]" in (r.get("displayTitle") or ""):
            return True
    return False


# ------------------------------------------------------------------ the round

def round_decision(switch, trigger):
    """-> (run the round's work?, reason). Only a chain or backstop round obeys the kill switch; a manual one runs once."""
    if switch.strip().lower() == "off" and trigger in ("chain", "backstop"):
        return False, "skipped: kill switch"
    return True, "ok"


def skip_round(out_dir, trigger, why):
    """Write the note of a round that did no work, and tell the workflow (the digest job must not run on it)."""
    print(f"round: {why} (FORGE_CONTINUOUS is off, trigger {trigger}); no jobs dispatched, no next round")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    note = {"v": VERSION, "skipped": why, "trigger": trigger, "switch": "off", "fail_streak": 0, "minutes": 0, "jobs": {},
            "started": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "run_id": os.environ.get("GITHUB_RUN_ID", "")}
    (out / "round.json").write_text(json.dumps(note, indent=1) + "\n", encoding="utf-8")
    for var, text in (("GITHUB_STEP_SUMMARY", f"**Forge round {why}.** FORGE_CONTINUOUS was `off` when this {trigger} run was created, "
                                               "so it did no work and no next round starts.\n"),
                      ("GITHUB_OUTPUT", "skipped=true\n")):
        path = os.environ.get(var)
        if path:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(text)
    return 0


def cmd_run(a):
    repo = os.environ["GITHUB_REPOSITORY"]
    kp_sha = os.environ["GITHUB_SHA"]
    pins = json.loads((Path(__file__).resolve().parent / "mutants" / "pins.json").read_text(encoding="utf-8"))["flynnos"]
    trigger = os.environ.get("IN_TRIGGER", "manual")
    go, why = round_decision(os.environ.get("FORGE_CONTINUOUS", ""), trigger)
    if not go:
        return skip_round(a.out, trigger, why)
    gh = Gh(repo, os.environ.get("GITHUB_REF_NAME", "main"), pins["repo"])
    try:
        resolved = R.resolve(pins["repo"], pins["commit"], "schedule", os.environ.get("IN_FLYNNOS_REF", ""))
    except ValueError as exc:
        print(f"round: {exc}", file=sys.stderr)
        return 2
    sha = resolved["commit"]
    now = utcnow()
    round_id = new_round_id(sha, now)
    seed = secrets.randbits(31)
    prev = gh.prev_round(os.environ.get("GITHUB_RUN_ID", ""))
    if prev and prev.get("flynnos_sha") != sha and trigger == "chain":
        trigger = "merge"
    publish = not prev or str(prev.get("started", ""))[:10] != now.strftime("%Y-%m-%d")
    cfg = {"round_id": round_id, "seed": seed, "flynnos_sha": sha, "kp_sha": kp_sha, "publish": publish}
    t0 = time.monotonic()
    started = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"round {round_id}: flynnos {sha[:12]}, kp {kp_sha[:12]}, trigger {trigger}, seed {seed}, publish {publish}", flush=True)
    jobs, stale = run_round(gh, cfg)
    elapsed = time.monotonic() - t0
    failed = round_failed(jobs)
    fail_streak = (int((prev or {}).get("fail_streak") or 0) + 1) if failed else 0
    switch = os.environ.get("FORGE_CONTINUOUS", "")
    note = {"fail_streak": fail_streak, "switch": switch.strip().lower(), "v": VERSION, "round_id": round_id, "trigger": trigger, "flynnos_sha": sha, "kp_sha": kp_sha, "seed": seed,
            "publish": publish, "started": started, "ended": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "minutes": round(elapsed / 60, 1), "stale": stale, "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "jobs": jobs}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "round.json").write_text(json.dumps(note, indent=1) + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(render_md(note))
    print(render_md(note))
    return 0


def render_md(note):
    lines = []
    if note.get("switch") == "off":
        lines += ["**FORGE_CONTINUOUS is off: this was one round only and no next round will start.** "
                  "To resume the chain, delete the repository variable (or set it to anything but `off`) "
                  "and run forge-round again; running it by hand while the variable is `off` never resumes the chain.", ""]
    if note.get("fail_streak"):
        lines += [f"This is failed round {note['fail_streak']} in a row; the next one waits {gap_minutes(note['fail_streak'])} minutes.", ""]
    lines += [f"## Forge round {note['round_id']}", "",
             f"flynnos `{note['flynnos_sha'][:12]}`, trigger {note['trigger']}, seed {note['seed']}, "
             f"{note['minutes']} min{', stopped early (main moved)' if note.get('stale') else ''}.", "",
             "| job | kind | state | result | minutes |", "| --- | --- | --- | --- | --- |"]
    for n, j in note["jobs"].items():
        lines.append(f"| {n} | {j['kind']} | {j['state']} | {j['conclusion']} | {j.get('minutes') or '-'} |")
    return "\n".join(lines) + "\n\n"


# ------------------------------------------------------------ chain and backstop

def next_decision(switch, in_flight):
    """-> (dispatch?, reason). switch: the FORGE_CONTINUOUS value; in_flight: other rounds queued or running."""
    if switch.strip().lower() == "off":
        return False, "FORGE_CONTINUOUS is off: the chain stops here"
    if in_flight:
        return False, "another round is already queued or running"
    return True, "ok"


def cmd_next(a):
    repo = os.environ["GITHUB_REPOSITORY"]
    gh = Gh(repo)
    try:
        note = json.loads(Path(a.round).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # the round job died before it wrote one: count it as a failed round on top of the last one
        prev = gh.prev_round(os.environ.get("GITHUB_RUN_ID", ""))
        note = {"minutes": 0, "fail_streak": int((prev or {}).get("fail_streak") or 0) + 1}
    own = str(os.environ.get("GITHUB_RUN_ID", ""))
    # vars are fixed when the run is created, so this is the value from the start of the run; round_decision
    # stops a chain run created after the switch was set before it does any work (FT-1255)
    switch = os.environ.get("FORGE_CONTINUOUS", "")
    in_flight = [r for status in ("queued", "in_progress", "pending", "waiting")
                 for r in gh.list_runs(workflow="forge-round.yml", status=status, limit=20)
                 if str(r["databaseId"]) != own]
    ok, why = next_decision(switch, in_flight)
    print(f"next round: {why}")
    if not ok:
        return 0
    wait = gap_minutes(int(note.get("fail_streak") or 0)) * 60 - note["minutes"] * 60
    if wait > 0:
        time.sleep(wait)
    gh.dispatch("forge-round.yml", {"trigger": "chain"})
    print("dispatched the next round")
    return 0


def backstop_decision(switch, runs, now, hours=BACKSTOP_HOURS):
    """Start a round only if the chain is on and no round started (or is waiting) in the last `hours`."""
    if switch.strip().lower() == "off":
        return False, "FORGE_CONTINUOUS is off"
    for r in runs:
        if r.get("status") != "completed":
            return False, "a round is queued or running"
        try:
            age_h = (now - parse_ts(r["createdAt"])).total_seconds() / 3600
        except (KeyError, ValueError):
            continue
        if age_h < hours:
            return False, f"a round started {age_h:.1f} h ago"
    return True, "no round in the last %d h" % hours


def cmd_backstop(a):
    gh = Gh(os.environ["GITHUB_REPOSITORY"])
    switch = os.environ.get("FORGE_CONTINUOUS", "")
    runs = gh.list_runs(workflow="forge-round.yml", limit=10)
    ok, why = backstop_decision(switch, runs, utcnow())
    print(f"backstop: {why}")
    if ok:
        gh.dispatch("forge-round.yml", {"trigger": "backstop"})
        print("dispatched a round")
    return 0


def median_minutes(notes):
    xs = [n["minutes"] for n in notes if isinstance(n.get("minutes"), (int, float))]
    return round(statistics.median(xs), 1) if xs else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    n = sub.add_parser("next")
    n.add_argument("--round", required=True)
    sub.add_parser("backstop")
    a = ap.parse_args(argv)
    return {"run": cmd_run, "next": cmd_next, "backstop": cmd_backstop}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
