"""Score the real Tentacle's warn-mode output against a scenario's truth (FT-1379).

    python3 -m forge.lab_score names --flynnos-src flynnos-src --out playbooks.json
    python3 -m forge.lab_score one   --bundle bundle/oom-kill-stress-ng --playbooks playbooks.json
    python3 -m forge.lab_score table --in scores --out score-out

`names` checks every scenario's expected playbook against the playbooks that really
exist in kora-core at the flynnos commit under test, and writes that list.
`one` scores one bundle: it reads truth.json, meta.json, extra/tentacle-status.json and
tentacle.jsonl and writes score.json next to them. `table` joins many score.json files into
forge-score.json (the file the Forge digest can import) and a markdown table.

The formats are in docs/score-format.md. The rules follow the lab scorer in
crates/kora/src/lab/mod.rs so the two agree: a plan counts when its trigger event falls
between the injection and the end of the repair plus 120 s, `new_template` is a signal
and never a detection, and `none` means no plan at all.

Python standard library only (3.11 for tomllib). Nothing here reads a secret.
"""
import argparse
import fnmatch
import json
import os
import re
import sys
import tomllib
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 1
SCORE_FORMAT = "kora-proving-ground-score"
GRACE_MS = 120_000          # after the repair a plan still counts (the lab scorer's GRACE_MS)
NOVEL = "new_template"      # a signal, not a detection of the fault
MAX_PLANS = 20              # plans listed per scenario in score.json
NO_DATA = {"inject_failed", "setup_failed", "harness_error", "collect_failed", "scrub_failed"}
SOURCES_WITH_LINES = {"journal", "kernel", "docker", "file"}

# Outcomes. A real expected playbook gives caught, wrong_playbook or missed. `none` gives
# quiet or false_alarm. `gap` (Kora has no playbook for the fault) gives gap_noticed or
# gap_silent and is never counted as caught or missed. The rest are not scored.
OUTCOMES = ("caught", "wrong_playbook", "missed", "quiet", "false_alarm",
            "gap_noticed", "gap_silent", "not_run", "tentacle_failed", "invalid_run", "bad_name")
SCORED = ("caught", "wrong_playbook", "missed", "quiet", "false_alarm")


# --------------------------------------------------------------------- helpers

def parse_utc_ms(text):
    """'2026-12-16T03:00:10.123Z' -> unix ms, or None."""
    if not isinstance(text, str) or not text:
        return None
    try:
        t = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ" if "." in text else "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return int(t.replace(tzinfo=timezone.utc).timestamp() * 1000)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def step_text(step):
    """A plan step the way kora-core prints it: verb:arg:arg."""
    verb = str(step.get("verb", ""))
    return ":".join([verb, *[str(a) for a in step.get("args", [])]])


def plan_matches(expected, actual):
    """Exact verbs and targets. A * in an expected argument matches any one argument."""
    if len(expected) != len(actual):
        return False
    for want, got in zip(expected, actual):
        w, g = want.split(":"), got.split(":")
        if len(w) != len(g) or w[0] != g[0]:
            return False
        if not all(fnmatch.fnmatchcase(b, a) for a, b in zip(w[1:], g[1:])):
            return False
    return True


def load_tentacle(path):
    """-> (events, plans, heartbeats, bad_lines). Unreadable lines are counted, never fatal."""
    events, plans, beats, bad = [], [], 0, 0
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                bad += 1
                continue
            kind = obj.get("kind") if isinstance(obj, dict) else None
            if kind == "event" and isinstance(obj.get("event"), dict):
                events.append(obj["event"])
            elif kind == "would_have" and isinstance(obj.get("would_have"), dict):
                plans.append(obj["would_have"])
            elif kind == "heartbeat":
                beats += 1
            else:
                bad += 1
    return events, plans, beats, bad


def plan_ready(w):
    """kora-core's WouldHave::ready: nothing blocked it and every confirm check passed."""
    pre = w.get("preconditions") or []
    return not w.get("blocked") and all(p.get("outcome") == "passed" for p in pre if isinstance(p, dict))


# ----------------------------------------------------------------- playbook names

def real_playbooks(src):
    """The playbooks kora-core really embeds at this flynnos checkout: {name: {file, remedy}}.

    The embedded list is pack.rs's include_str! lines; a stray toml in the folder that pack.rs
    does not embed is not a playbook. Raises ValueError when the checkout is not usable.
    """
    root = Path(src) / "crates" / "kora-core"
    folder = root / "playbooks"
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder: is {src} a flynnos checkout?")
    pack = root / "src" / "pack.rs"
    embedded = None
    if pack.is_file():
        embedded = set(re.findall(r'include_str!\("\.\./playbooks/([A-Za-z0-9_.\-]+\.toml)"\)', pack.read_text(encoding="utf-8")))
        if not embedded:
            raise ValueError("found no embedded playbook files in pack.rs: has its shape changed?")
    out = {}
    for f in sorted(folder.glob("*.toml")):
        if embedded is not None and f.name not in embedded:
            continue
        data = tomllib.loads(f.read_text(encoding="utf-8"))
        for name, body in (data.get("playbook") or {}).items():
            out[name] = {"file": f.name, "remedy": list(body.get("remedy") or []), "mode": body.get("mode", "")}
    if embedded is not None:
        gone = sorted(embedded - {f.name for f in folder.glob("*.toml")})
        if gone:
            raise ValueError(f"pack.rs embeds files that are not in playbooks/: {gone}")
    if not out:
        raise ValueError("found no playbooks")
    return out


def check_names(real, scenarios_dir):
    """-> (errors, summary). Every expected playbook is a real name, none, or an honest gap."""
    errors, counts, gaps = [], Counter(), []
    for path in sorted(Path(scenarios_dir).glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        exp = data.get("expected", {})
        name = exp.get("playbook", "")
        sid = path.stem
        if name == "none":
            counts["none"] += 1
        elif name == "gap":
            counts["gap"] += 1
            want = exp.get("wanted_playbook", "")
            if want in real:
                errors.append(f"{sid}: marked as a gap, but kora-core now has the playbook {want!r}: "
                              f"set playbook = \"{want}\" (and its plan) so it is scored")
            gaps.append({"scenario": sid, "wanted_playbook": want})
        elif name in real:
            counts["real"] += 1
        else:
            counts["missing"] += 1
            errors.append(f"{sid}: expected playbook {name!r} does not exist in kora-core. Use a real name "
                          f"({len(real)} exist), or playbook = \"gap\" with wanted_playbook if Kora has none")
    return errors, {"scenarios": sum(counts.values()), "real": counts["real"], "none": counts["none"],
                    "gap": counts["gap"], "missing": counts["missing"], "gaps": gaps}


def cmd_names(a):
    try:
        real = real_playbooks(a.flynnos_src)
    except ValueError as exc:
        print(f"names: {exc}", file=sys.stderr)
        return 2
    errors, summary = check_names(real, a.scenarios)
    doc = {"schema": SCHEMA, "flynnos_sha": a.flynnos_sha, "playbooks": real, "names": sorted(real),
           "check": {"ok": not errors, "errors": errors, **summary}}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    line = (f"playbook names at flynnos {a.flynnos_sha[:12] or '(unknown sha)'}: {summary['scenarios']} scenarios, "
            f"{summary['real']} with a real playbook, {summary['none']} expecting none, {summary['gap']} gaps, "
            f"{summary['missing']} with a name that does not exist ({len(real)} playbooks exist)")
    print(line)
    for e in errors:
        print(f"error: {e}")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(f"**Playbook names.** {line}\n\n" + "".join(f"- {e}\n" for e in errors) + ("\n" if errors else ""))
    return 1 if errors else 0


# --------------------------------------------------------------------- scoring one

def tentacle_state(bundle, truth, meta, loaded, reason_env):
    """-> (state, reason, status_doc). state: ran, not_run, failed."""
    status = read_json(bundle / "extra" / "tentacle-status.json", {}) or {}
    target = truth.get("target", "")
    if status.get("state") == "cannot_run":
        return "not_run", f"the binary could not run on the target: {status.get('error', 'unknown error')}"[:300], status
    if status.get("state") == "started":
        if loaded is None:
            return "failed", "the Tentacle started but tentacle.jsonl is not in the bundle", status
        events, plans, beats, _bad = loaded
        if not (events or plans or beats) and status.get("alive_at_stop") is False:
            return "failed", "the Tentacle exited before the end and wrote nothing (see extra/tentacle.err)", status
        return "ran", "", status
    # No status file: the hook did not run. Say why, never leave it blank.
    if target == "haos":
        return "not_run", "haos target: Home Assistant OS has no bash or python, its own collector has no Tentacle hook", status
    if reason_env:
        return "not_run", reason_env[:300], status
    if meta.get("collector") != "tentacle":
        return "not_run", "this run did not ask for the Tentacle (TENTACLE_BIN was not set)", status
    return "not_run", "no extra/tentacle-status.json in the bundle: the collector did not start the Tentacle", status


def score_bundle(bundle, playbooks=None, flynnos_sha="", flynnos_source="", reason_env=""):
    bundle = Path(bundle)
    truth = read_json(bundle / "truth.json")
    if not isinstance(truth, dict):
        return {"schema": SCHEMA, "format": SCORE_FORMAT, "scenario_id": bundle.name, "outcome": "invalid_run",
                "reason": "no readable truth.json in the bundle", "flynnos_sha": flynnos_sha}
    meta = read_json(bundle / "meta.json", {}) or {}
    exp = truth.get("expected_playbook", "")
    wanted = truth.get("expected_playbook_wanted")
    plan = truth.get("expected_plan")
    run_status = (truth.get("result") or {}).get("status", "unknown")
    inj = parse_utc_ms(truth.get("inject_start_utc"))
    rep = parse_utc_ms(truth.get("repair_end_utc")) or parse_utc_ms(truth.get("inject_end_utc"))
    doc = OrderedDict(schema=SCHEMA, format=SCORE_FORMAT, scenario_id=truth.get("scenario_id", bundle.name),
                      category=truth.get("category", ""), target=truth.get("target", ""),
                      flynnos_sha=flynnos_sha, flynnos_source=flynnos_source,
                      run_status=run_status, run_error=(truth.get("result") or {}).get("error", ""),
                      expected=OrderedDict(playbook=exp, wanted_playbook=wanted, plan=plan))
    doc["tentacle"] = OrderedDict(state="", reason="", version="")
    doc["outcome"] = ""
    doc["reason"] = ""

    def done(outcome, reason=""):
        doc["outcome"], doc["reason"] = outcome, reason
        return doc

    loaded = load_tentacle(bundle / "tentacle.jsonl")
    state, why, status = tentacle_state(bundle, truth, meta, loaded, reason_env)
    doc["tentacle"].update(state=state, reason=why, version=str(status.get("version", "")))
    if run_status in NO_DATA or inj is None or rep is None:
        return done("invalid_run", f"the scenario run itself failed ({run_status}): {truth.get('result', {}).get('error', '')}"[:300])
    if exp not in ("none", "gap") and playbooks is not None and exp not in set(playbooks.get("names", [])):
        return done("bad_name", f"expected playbook {exp!r} does not exist in kora-core at this flynnos commit")
    if state == "not_run":
        return done("not_run", why)
    if state == "failed":
        return done("tentacle_failed", why)

    events, plans, beats, bad = loaded
    hi = rep + GRACE_MS
    in_window = lambda at: inj <= at <= hi  # noqa: E731
    listed, real_plans = [], []
    for w in plans:
        pb = str(w.get("playbook", ""))
        trig = (w.get("trigger") or {}).get("time_ms", w.get("at_ms", 0))
        acts = [step_text(s) for s in (w.get("actions") or []) if isinstance(s, dict)]
        rec = OrderedDict(playbook=pb, rel_s=round((trig - inj) / 1000, 1), mode=str(w.get("mode", "")),
                          ready=plan_ready(w), actions=acts, blocked=list(w.get("blocked") or []))
        listed.append(rec)
        if pb != NOVEL:
            real_plans.append((pb, trig, acts, rec))
    novel = sum(1 for w in plans if w.get("playbook") == NOVEL and in_window((w.get("trigger") or {}).get("time_ms", 0)))
    before = [p for p in real_plans if p[1] < inj]
    inside = [p for p in real_plans if in_window(p[1])]
    after = [p for p in real_plans if p[1] > hi]
    sources = Counter(str(e.get("source", "")) for e in events if in_window(e.get("time_ms", 0)))
    hints = []
    for d in truth.get("expected_detections", []):
        if d.get("source") in SOURCES_WITH_LINES and not d.get("absence") and d.get("template_hint"):
            h = str(d["template_hint"])
            seen = any(h in str(e.get("message", "")) for e in events if inj - 5000 <= e.get("time_ms", 0) <= hi)
            hints.append((h, seen))
    doc["tentacle"]["events"] = len(events)
    doc["tentacle"]["events_in_window"] = sum(sources.values())
    doc["tentacle"]["plans"] = len(plans)
    doc["tentacle"]["heartbeats"] = beats
    doc["tentacle"]["unreadable_lines"] = bad
    doc["hints"] = OrderedDict(of=len(hints), seen=sum(1 for _, s in hints if s),
                               unseen=[h[:80] for h, s in hints if not s])
    doc["plans"] = listed[:MAX_PLANS]
    doc["novel_in_window"] = novel
    doc["plans_before_injection"] = len(before)
    doc["plans_after_window"] = len(after)
    doc["careful"] = run_status != "ok"

    names_in = [p[0] for p in inside]
    if exp == "none":
        doc["false_alarms"] = len(real_plans)
        doc["false_alarm_playbooks"] = dict(Counter(p[0] for p in real_plans))
        return done("false_alarm" if real_plans else "quiet")
    doc["false_alarms"] = len(before)
    if exp == "gap":
        doc["noticed_playbooks"] = dict(Counter(names_in))
        return done("gap_noticed" if inside else "gap_silent")
    right = [p for p in inside if p[0] == exp]
    doc["extra_plans"] = len([p for p in inside if p[0] != exp])
    doc["extra_playbooks"] = dict(Counter(p[0] for p in inside if p[0] != exp))
    if right:
        first = min(right, key=lambda p: p[1])
        doc["time_to_detect_s"] = round((first[1] - inj) / 1000, 1)
        doc["plan_ready"] = any(r[3]["ready"] for r in right)
        if plan is None:
            doc["plan_exact"] = None
        else:
            doc["plan_exact"] = any(plan_matches(plan, p[2]) for p in right)
            if not doc["plan_exact"]:
                doc["plan_got"] = first[2]
        return done("caught")
    return done("wrong_playbook" if inside else "missed")


def cmd_one(a):
    playbooks = read_json(a.playbooks) if a.playbooks else None
    doc = score_bundle(a.bundle, playbooks, a.flynnos_sha, a.flynnos_source, os.environ.get("PG_TENTACLE_REASON", ""))
    out = Path(a.bundle) / "score.json"
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    extra = f" ({doc['reason']})" if doc.get("reason") else ""
    line = f"{doc['scenario_id']}: {doc['outcome']}{extra}"
    if doc["outcome"] == "caught" and doc.get("plan_exact") is False:
        line += f", but the plan was {doc.get('plan_got')} and not {doc['expected']['plan']}"
    print(line)
    return 0


# ------------------------------------------------------------------------ the table

def aggregate(scores, meta):
    """Join score.json documents into the forge-score document."""
    rows = OrderedDict()
    gaps, not_run = [], OrderedDict()
    for s in scores:
        o = s.get("outcome", "")
        exp = (s.get("expected") or {}).get("playbook", "")
        if o in ("not_run", "tentacle_failed", "invalid_run", "bad_name"):
            not_run.setdefault(f"{o}: {s.get('reason', '')}"[:200], []).append(s.get("scenario_id", ""))
            if exp not in ("none", "gap", ""):
                rows.setdefault(exp, _row(exp))["not_scored"] += 1
            continue
        if o in ("gap_noticed", "gap_silent"):
            gaps.append(OrderedDict(scenario=s["scenario_id"], wanted_playbook=(s.get("expected") or {}).get("wanted_playbook"),
                                    outcome=o, noticed=s.get("noticed_playbooks", {})))
            continue
        r = rows.setdefault(exp, _row(exp))
        r["runs"] += 1
        r[o] += 1
        r["false_alarm_plans"] += int(s.get("false_alarms", 0)) if exp != "none" else 0
        if o == "caught":
            r["plan_checked"] += 1 if s.get("plan_exact") is not None else 0
            r["plan_exact"] += 1 if s.get("plan_exact") else 0
            r["ready"] += 1 if s.get("plan_ready") else 0
            if "time_to_detect_s" in s:
                r["ttd"].append(s["time_to_detect_s"])
        r["extra_plans"] += int(s.get("extra_plans", 0))
        if exp == "none":
            r["false_alarm_plans"] += int(s.get("false_alarms", 0))
    by = []
    for name, r in rows.items():
        ttd = sorted(r.pop("ttd"))
        r["median_time_to_detect_s"] = ttd[len(ttd) // 2] if ttd else None
        by.append(r)
    real = [r for r in by if r["playbook"] not in ("none", "gap")]
    tot = {k: sum(r[k] for r in real) for k in ("runs", "caught", "wrong_playbook", "missed", "plan_checked", "plan_exact")}
    tot["false_alarm_plans"] = sum(r["false_alarm_plans"] for r in by)
    none = next((r for r in by if r["playbook"] == "none"), None)
    tot["quiet_runs"] = none["quiet"] if none else 0
    tot["false_alarm_runs"] = none["false_alarm"] if none else 0
    tot["gap_scenarios"] = len(gaps)
    tot["gap_noticed"] = sum(1 for g in gaps if g["outcome"] == "gap_noticed")
    tot["not_scored"] = sum(len(v) for v in not_run.values())
    tot["scenarios"] = len(scores)
    return OrderedDict(schema=SCHEMA, format="kora-proving-ground-score-table", generated_utc=meta.get("generated_utc", ""),
                       flynnos=OrderedDict(repo=meta.get("flynnos_repo", ""), sha=meta.get("flynnos_sha", ""), source=meta.get("flynnos_source", "")),
                       run=OrderedDict(id=meta.get("run_id", ""), url=meta.get("run_url", ""), event=meta.get("event", "")),
                       totals=tot, by_playbook=by, gaps=gaps,
                       not_scored=[OrderedDict(reason=k, scenarios=sorted(v)) for k, v in not_run.items()],
                       scenarios=[OrderedDict((k, s.get(k)) for k in ("scenario_id", "category", "target", "outcome", "reason",
                                                                       "plan_exact", "time_to_detect_s", "false_alarms")
                                              if k in s) | {"expected_playbook": (s.get("expected") or {}).get("playbook", "")}
                                  for s in sorted(scores, key=lambda x: x.get("scenario_id", ""))])


def _row(name):
    return OrderedDict(playbook=name, runs=0, caught=0, wrong_playbook=0, missed=0, quiet=0, false_alarm=0,
                       plan_checked=0, plan_exact=0, ready=0, false_alarm_plans=0, extra_plans=0, not_scored=0, ttd=[])


def render_md(t):
    tot, sha = t["totals"], t["flynnos"]["sha"]
    out = [f"### Kora exam: the real Tentacle against {tot['scenarios']} scenarios",
           "",
           f"flynnos `{sha[:12] or 'unknown'}` ({t['flynnos']['source'] or 'unknown'}), Tentacle in warn mode, no config file (its defaults). "
           "A plan counts when its trigger falls between the injection and 120 s after the repair.",
           ""]
    if tot["runs"] or tot["quiet_runs"] or tot["false_alarm_runs"]:
        out.append(f"**Scored on a real playbook: {tot['runs']} runs.** caught {tot['caught']}, wrong playbook {tot['wrong_playbook']}, "
                   f"missed {tot['missed']}; exact plan {tot['plan_exact']} of {tot['plan_checked']} checked. "
                   f"Expected to stay quiet: {tot['quiet_runs']} quiet, {tot['false_alarm_runs']} false alarms. "
                   f"Gaps (Kora has no playbook): {tot['gap_scenarios']}, of which she planned something for {tot['gap_noticed']}. "
                   f"Not scored: {tot['not_scored']}.")
        out.append("")
    out += ["| expected playbook | runs | caught | wrong playbook | missed | exact plan | false-alarm plans | median s to plan |",
            "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in t["by_playbook"]:
        if r["playbook"] == "none":
            out.append(f"| none (must stay quiet) | {r['runs']} | quiet {r['quiet']} | | false alarm {r['false_alarm']} | | {r['false_alarm_plans']} | |")
            continue
        plan = f"{r['plan_exact']}/{r['plan_checked']}" if r["plan_checked"] else ""
        med = "" if r["median_time_to_detect_s"] is None else r["median_time_to_detect_s"]
        out.append(f"| `{r['playbook']}` | {r['runs']} | {r['caught']} | {r['wrong_playbook']} | {r['missed']} | {plan} | {r['false_alarm_plans']} | {med} |")
    if t["gaps"]:
        out += ["", "**Gaps: scenarios whose fault Kora has no playbook for** (not counted as caught or missed)", "",
                "| scenario | playbook it would need | what Kora planned |", "|---|---|---|"]
        for g in t["gaps"]:
            said = ", ".join(f"{k} x{v}" for k, v in g["noticed"].items()) or "nothing"
            out.append(f"| {g['scenario']} | `{g['wanted_playbook']}` | {said} |")
    if t["not_scored"]:
        out += ["", "**Not scored, and why**", ""]
        for n in t["not_scored"]:
            ids = ", ".join(n["scenarios"][:12]) + (f" and {len(n['scenarios']) - 12} more" if len(n["scenarios"]) > 12 else "")
            out.append(f"- {n['reason']} ({len(n['scenarios'])}): {ids}")
    return "\n".join(out) + "\n"


def cmd_table(a):
    scores = []
    for p in sorted(Path(a.indir).rglob("score.json")):
        d = read_json(p)
        if isinstance(d, dict) and d.get("format") == SCORE_FORMAT:
            scores.append(d)
    if not scores:
        print("table: no score.json files found: nothing was scored", file=sys.stderr)
        return 1
    meta = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "flynnos_repo": a.flynnos_repo, "flynnos_sha": a.flynnos_sha, "flynnos_source": a.flynnos_source,
            "run_id": os.environ.get("GITHUB_RUN_ID", ""), "event": os.environ.get("GITHUB_EVENT_NAME", ""),
            "run_url": (f"{os.environ.get('GITHUB_SERVER_URL', '')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/"
                        f"{os.environ.get('GITHUB_RUN_ID', '')}") if os.environ.get("GITHUB_RUN_ID") else ""}
    table = aggregate(scores, meta)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "forge-score.json").write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")
    md = render_md(table)
    (out / "forge-score.md").write_text(md, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    print(md)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("names")
    n.add_argument("--flynnos-src", required=True)
    n.add_argument("--scenarios", default="scenarios")
    n.add_argument("--flynnos-sha", default="")
    n.add_argument("--out", default="")
    o = sub.add_parser("one")
    o.add_argument("--bundle", required=True)
    o.add_argument("--playbooks", default="")
    o.add_argument("--flynnos-sha", default="")
    o.add_argument("--flynnos-source", default="")
    t = sub.add_parser("table")
    t.add_argument("--in", dest="indir", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--flynnos-repo", default="")
    t.add_argument("--flynnos-sha", default="")
    t.add_argument("--flynnos-source", default="")
    a = ap.parse_args(argv)
    return {"names": cmd_names, "one": cmd_one, "table": cmd_table}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
