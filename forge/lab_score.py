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
OUTCOMES = ("caught", "noticed_wrong_fix", "wrong_playbook", "missed", "unseen", "quiet", "false_alarm",
            "gap_noticed", "gap_silent", "blind", "masked", "tentacle_died", "no_score", "not_testable",
            "not_run", "tentacle_failed", "invalid_run", "bad_name")
SCORED = ("caught", "wrong_playbook", "missed", "quiet", "false_alarm")
# Outcomes that say nothing about Kora: the Tentacle could not see the fault (blind), it was not there
# (not_run, tentacle_failed, tentacle_died), the run broke (invalid_run), or the expected playbook had
# already been used up by a start-up plan (masked). Each has its own line in the table.
NOT_SCORED = ("blind", "masked", "tentacle_died", "no_score", "not_testable", "not_run", "tentacle_failed", "invalid_run", "bad_name")
NOISE_FILE = Path(__file__).with_name("runner_noise.json")


def load_noise(path=None):
    """The runner's own failing units, by exact name (forge/runner_noise.json). A plan whose trigger is one of
    them is about the runner, not about the fault, and is counted apart."""
    doc = read_json(path or NOISE_FILE, {}) or {}
    return set(doc.get("units", []))


# What the Tentacle's start line calls the collector that reads each source of log line.
# `file` (a plain log file) has no collector at all; `app` is read by the opt-in apps collector.
COLLECTOR_FOR = {"journal": "journal", "kernel": "kmsg", "systemd": "systemd", "docker": "docker",
                 "metrics": "metrics", "smart": "smart", "packages": "packages", "network": "network",
                 "app": "apps", "file": None}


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
    """Exact verbs and targets. In an expected argument `*` matches any one argument, and `@name`
    matches any one argument but every `@name` in the plan must be the same value (a verify target
    equals the mount target it checks)."""
    if len(expected) != len(actual):
        return False
    bound = {}
    for want, got in zip(expected, actual):
        w, g = want.split(":"), got.split(":")
        if len(w) != len(g) or w[0] != g[0]:
            return False
        for a, b in zip(w[1:], g[1:]):
            if a.startswith("@"):
                if bound.setdefault(a, b) != b:
                    return False
            elif not fnmatch.fnmatchcase(b, a):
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
            out[name] = {"file": f.name, "remedy": list(body.get("remedy") or []), "mode": body.get("mode", ""),
                         "source": (body.get("match") or {}).get("source", "")}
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
    """-> (state, reason, status_doc). state: ran, not_run, failed. Reasons are fixed text, never raw output."""
    status = read_json(bundle / "extra" / "tentacle-status.json", {}) or {}
    target = truth.get("target", "")
    if status.get("state") == "cannot_run":
        return "not_run", "the binary could not run on the target (extra/tentacle-status.json has the first line it printed)", status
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


def started_collectors(bundle):
    """The collectors named in the Tentacle's own start line (extra/tentacle.err), or None if it has none."""
    try:
        text = (Path(bundle) / "extra" / "tentacle.err").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"started: device \S+, \w+ mode, collectors ([a-z_,]+)", text)
    return {c for c in m.group(1).split(",") if c} if m else None


def event_texts(e):
    """The ways a hint may read in one Tentacle event: the message alone, and with the unit, the syslog
    identifier (the tag) or the field values in front, since the Tentacle keeps those outside the message."""
    msg = str(e.get("message", ""))
    f = e.get("fields") if isinstance(e.get("fields"), dict) else {}
    out = [msg]
    for prefix in (e.get("unit"), f.get("identifier"), f.get("container"), f.get("name")):
        if prefix:
            out.append(f"{prefix}: {msg}")
    out.append(msg + ", " + ", ".join(f"{k}={v}" for k, v in f.items()))
    return out


def record_only(actions):
    return bool(actions) and all(a.split(":")[0] == "record" for a in actions)


def score_bundle(bundle, playbooks=None, flynnos_sha="", flynnos_source="", reason_env="", noise=None):
    noise = load_noise() if noise is None else noise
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
    # The run's own error text is not copied here: it can carry raw output the scrubber has not seen.
    doc = OrderedDict(schema=SCHEMA, format=SCORE_FORMAT, scenario_id=truth.get("scenario_id", bundle.name),
                      category=truth.get("category", ""), target=truth.get("target", ""),
                      flynnos_sha=flynnos_sha, flynnos_source=flynnos_source,
                      run_status=run_status,
                      expected=OrderedDict(playbook=exp, wanted_playbook=wanted, plan=plan))
    doc["tentacle"] = OrderedDict(state="", reason="", version="")
    doc["outcome"] = ""
    doc["reason"] = ""

    def done(outcome, reason=""):
        doc["outcome"], doc["reason"] = outcome, reason
        return doc

    loaded = load_tentacle(bundle / "tentacle.jsonl")
    state, why, status = tentacle_state(bundle, truth, meta, loaded, reason_env)
    doc["tentacle"].update(state=state, reason=why, version=str(status.get("version", ""))[:40])
    if run_status in NO_DATA or inj is None or rep is None:
        return done("invalid_run", f"the scenario run itself failed (status {run_status}); see truth.json in the bundle")
    if exp not in ("none", "gap") and playbooks is not None and exp not in set(playbooks.get("names", [])):
        return done("bad_name", f"expected playbook {exp!r} does not exist in kora-core at this flynnos commit")
    if state == "not_run":
        return done("not_run", why)
    if state == "failed":
        return done("tentacle_failed", why)

    events, plans, beats, bad = loaded
    hi = rep + GRACE_MS
    in_window = lambda at: inj <= at <= hi  # noqa: E731
    listed, real_plans, noise_plans = [], [], 0
    for w in plans:
        pb = str(w.get("playbook", ""))
        trig = (w.get("trigger") or {}).get("time_ms", w.get("at_ms", 0))
        if str((w.get("trigger") or {}).get("unit", "")) in noise:
            # About the runner's own failing unit, not about the fault: counted apart, never scored.
            noise_plans += 1
            listed.append(OrderedDict(playbook=pb, rel_s=round((trig - inj) / 1000, 1), runner_noise=True))
            continue
        acts = [step_text(s) for s in (w.get("actions") or []) if isinstance(s, dict)]
        rec = OrderedDict(playbook=pb, rel_s=round((trig - inj) / 1000, 1), mode=str(w.get("mode", "")),
                          ready=plan_ready(w), actions=acts, blocked=list(w.get("blocked") or []))
        listed.append(rec)
        if pb != NOVEL:
            real_plans.append((pb, trig, acts, rec))
    novel = sum(1 for w in plans if w.get("playbook") == NOVEL and in_window((w.get("trigger") or {}).get("time_ms", 0)))
    startup = [p for p in real_plans if p[1] < inj]      # before the injection: start-up, never the fault
    inside = [p for p in real_plans if in_window(p[1])]
    after = [p for p in real_plans if p[1] > hi]
    sources = Counter(str(e.get("source", "")) for e in events if in_window(e.get("time_ms", 0)))

    # What the fault writes, and whether any collector the Tentacle started reads that.
    wanted_src = [d for d in truth.get("expected_detections", []) if not d.get("absence") and d.get("source")]
    started = started_collectors(bundle)
    hints = []
    for d in wanted_src:
        if d.get("source") in SOURCES_WITH_LINES and d.get("template_hint"):
            h = str(d["template_hint"])
            seen = any(h in t for e in events if inj - 5000 <= e.get("time_ms", 0) <= hi for t in event_texts(e))
            hints.append((h, seen))
    need = sorted({d["source"] for d in wanted_src})
    readable = [s for s in need if COLLECTOR_FOR.get(s, "?") is not None and (started is None or COLLECTOR_FOR.get(s, s) in started)]
    unreadable = [s for s in need if s not in readable]
    # Blind means it could not see the fault. If one of the fault's lines is in the Tentacle's events
    # (under whatever source it gave it), it saw it, and what followed is Kora's to answer for.
    blind = bool(need) and not readable and not any(seen for _, seen in hints)

    doc["tentacle"]["events"] = len(events)
    doc["tentacle"]["events_in_window"] = sum(sources.values())
    doc["tentacle"]["plans"] = len(plans)
    doc["tentacle"]["heartbeats"] = beats
    doc["tentacle"]["unreadable_lines"] = bad
    doc["tentacle"]["collectors"] = sorted(started) if started is not None else None
    doc["tentacle"]["alive_at_stop"] = status.get("alive_at_stop")
    doc["sources"] = OrderedDict(needed=need, readable=readable, no_collector=unreadable)
    doc["hints"] = OrderedDict(of=len(hints), seen=sum(1 for _, s in hints if s),
                               unseen=[h[:80] for h, s in hints if not s])
    doc["plans"] = listed[:MAX_PLANS]
    doc["novel_in_window"] = novel
    doc["runner_noise_plans"] = noise_plans
    doc["startup_plans"] = len(startup)
    doc["startup_playbooks"] = dict(Counter(p[0] for p in startup))
    doc["plans_after_window"] = len(after)
    doc["careful"] = run_status != "ok"
    # Not running at the end, or it had to be killed because it did not stop when asked.
    died = status.get("alive_at_stop") is False or status.get("exited_cleanly") is False
    related = truth.get("expected_related") or []
    rtarget = truth.get("expected_related_target") or ""
    triage = truth.get("expected_triage")
    if isinstance(triage, dict):
        doc["triage"] = OrderedDict(side=str(triage.get("side", "")), note=str(triage.get("note", "")))
    if truth.get("expected_untestable"):
        return done("not_testable", str(truth["expected_untestable"])[:300])

    names_in = [p[0] for p in inside]
    if exp == "none":
        # Only what the Tentacle planned from the injection on counts. A quiet machine that planned
        # something at start-up is reported in its own column, not blamed on the scenario.
        late = [p for p in real_plans if p[1] >= inj]
        doc["false_alarms"] = len(late)
        doc["false_alarm_playbooks"] = dict(Counter(p[0] for p in late))
        if late:
            return done("false_alarm")
        return done("tentacle_died", "the Tentacle was not running at the end, so a quiet run proves nothing") if died else done("quiet")
    doc["false_alarms"] = 0
    right = [p for p in inside if p[0] == exp]
    if exp == "gap":
        doc["noticed_playbooks"] = dict(Counter(names_in))
        if inside:
            return done("gap_noticed")
        if blind:
            return done("blind", "no collector reads " + ", ".join(unreadable))
        return done("tentacle_died", "the Tentacle was not running at the end") if died else done("gap_silent")
    doc["extra_plans"] = len([p for p in inside if p[0] != exp])
    doc["extra_playbooks"] = dict(Counter(p[0] for p in inside if p[0] != exp))
    if right:
        first = min(right, key=lambda p: p[1])
        doc["time_to_detect_s"] = round((first[1] - inj) / 1000, 1)
        doc["plan_ready"] = any(r[3]["ready"] for r in right)
        if plan is None:
            doc["plan_exact"] = None
        else:
            hit = [p for p in right if plan_matches(plan, p[2])]
            doc["plan_exact"] = bool(hit)
            doc["plan_record_only"] = bool(hit) and record_only(hit[0][2])
            if not hit:
                doc["plan_got"] = first[2]
        return done("caught")
    # Nothing right in the window. Say why before blaming Kora.
    if blind:
        return done("blind", "no collector reads " + ", ".join(unreadable) + " (collectors started: " +
                    (",".join(sorted(started)) if started else "unknown") + ")")
    if died:
        return done("tentacle_died", "the Tentacle was not running at the end of the run")
    if not inside and any(p[0] == exp for p in startup):
        return done("masked", f"{exp} was already planned during the warm-up, so its cooldown may have hidden the fault")
    near = [p for p in inside if p[0] in related and (not rtarget or any(rtarget in a for a in p[2]))]
    if near:
        doc["noticed_playbooks"] = dict(Counter(p[0] for p in near))
        return done("noticed_wrong_fix", "a plan about the right thing, from " + ", ".join(sorted({p[0] for p in near})) +
                    " and not " + exp)
    if inside:
        return done("wrong_playbook")
    # Missed only when the Tentacle saw the line. Not one expected line in its events is a different finding.
    if hints and not any(seen for _, seen in hints):
        return done("unseen", f"none of the {len(hints)} expected log lines is in the Tentacle's events")
    return done("missed")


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

def aggregate(scores, meta, planned=None):
    """Join score.json documents into the forge-score document. `planned` is the list of scenario ids
    the run was supposed to score: one with no score.json is reported as no_score, never dropped."""
    rows = OrderedDict()
    gaps, apart, triage = [], OrderedDict(), []
    startup = noise = 0
    scored_ids = {s.get("scenario_id", "") for s in scores}
    for s in scores:
        o = s.get("outcome", "")
        exp = (s.get("expected") or {}).get("playbook", "")
        startup += int(s.get("startup_plans", 0) or 0)
        noise += int(s.get("runner_noise_plans", 0) or 0)
        if o in ("missed", "unseen", "noticed_wrong_fix") and s.get("triage"):
            triage.append(OrderedDict(scenario=s.get("scenario_id", ""), outcome=o, expected=exp, **s["triage"]))
        if o in NOT_SCORED:
            apart.setdefault(o, OrderedDict()).setdefault(s.get("reason", "")[:200], []).append(s.get("scenario_id", ""))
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
        r["startup_plans"] += int(s.get("startup_plans", 0) or 0)
        if exp == "none":
            r["false_alarm_plans"] += int(s.get("false_alarms", 0))
        if o == "caught":
            r["plan_checked"] += 1 if s.get("plan_exact") is not None else 0
            r["plan_exact"] += 1 if s.get("plan_exact") else 0
            r["record_only"] += 1 if s.get("plan_record_only") else 0
            r["no_confirm_check"] += 1 if s.get("plan_ready") else 0
            if "time_to_detect_s" in s:
                r["ttd"].append(s["time_to_detect_s"])
        r["extra_plans"] += int(s.get("extra_plans", 0))
    missing = sorted(set(planned or []) - scored_ids)
    if missing:
        apart.setdefault("no_score", OrderedDict())["planned but no score.json came back (the job did not finish, or its score step failed)"] = missing
    unplanned = sorted(scored_ids - set(planned)) if planned else []
    by = []
    for name, r in rows.items():
        ttd = sorted(r.pop("ttd"))
        r["median_time_to_detect_s"] = ttd[len(ttd) // 2] if ttd else None
        by.append(r)
    real = [r for r in by if r["playbook"] not in ("none", "gap")]
    tot = {k: sum(r[k] for r in real) for k in ("runs", "caught", "noticed_wrong_fix", "wrong_playbook", "missed", "unseen", "plan_checked", "plan_exact",
                                                "record_only", "no_confirm_check", "extra_plans")}
    none = next((r for r in by if r["playbook"] == "none"), None)
    tot["quiet_runs"] = none["quiet"] if none else 0
    tot["false_alarm_runs"] = none["false_alarm"] if none else 0
    tot["false_alarm_plans"] = none["false_alarm_plans"] if none else 0
    tot["startup_plans"] = startup
    tot["runner_noise_plans"] = noise
    tot["gap_scenarios"] = len(gaps)
    tot["gap_noticed"] = sum(1 for g in gaps if g["outcome"] == "gap_noticed")
    for o in NOT_SCORED:
        tot[o] = sum(len(v) for v in apart.get(o, {}).values())
    tot["not_scored"] = sum(tot[o] for o in NOT_SCORED)
    tot["scenarios"] = len(scores) + len(missing)
    return OrderedDict(schema=SCHEMA, format="kora-proving-ground-score-table", generated_utc=meta.get("generated_utc", ""),
                       flynnos=OrderedDict(repo=meta.get("flynnos_repo", ""), sha=meta.get("flynnos_sha", ""), source=meta.get("flynnos_source", "")),
                       run=OrderedDict(id=meta.get("run_id", ""), url=meta.get("run_url", ""), event=meta.get("event", "")),
                       totals=tot, by_playbook=by, gaps=gaps, unplanned=unplanned, triage=triage,
                       not_scored=[OrderedDict(outcome=o, reason=k, scenarios=sorted(v)) for o, d in apart.items() for k, v in d.items()],
                       scenarios=[OrderedDict((k, s.get(k)) for k in ("scenario_id", "category", "target", "outcome", "reason",
                                                                       "plan_exact", "plan_ready", "time_to_detect_s", "false_alarms",
                                                                       "startup_plans")
                                              if k in s) | {"expected_playbook": (s.get("expected") or {}).get("playbook", "")}
                                  for s in sorted(scores, key=lambda x: x.get("scenario_id", ""))])


def _row(name):
    return OrderedDict(playbook=name, runs=0, caught=0, noticed_wrong_fix=0, wrong_playbook=0, missed=0, unseen=0, quiet=0, false_alarm=0,
                       plan_checked=0, plan_exact=0, record_only=0, no_confirm_check=0, false_alarm_plans=0, extra_plans=0,
                       startup_plans=0, not_scored=0, ttd=[])


def render_md(t):
    tot, sha = t["totals"], t["flynnos"]["sha"]
    out = [f"### Kora exam: the real Tentacle against {tot['scenarios']} scenarios",
           "",
           f"flynnos `{sha[:12] or 'unknown'}` ({t['flynnos']['source'] or 'unknown'}), Tentacle in warn mode with a device-like config "
           "(Docker on where the target has it, roles for the scenario) and a warm-up before the injection. "
           "A plan counts when its trigger falls between the injection and 120 s after the repair; plans before the injection "
           "are start-up plans and have their own column.",
           ""]
    out.append(f"**Scored on a real playbook: {tot['runs']} runs.**")
    out += ["",
            f"- **caught {tot['caught']}** (of which record only {tot['record_only']}, ready: not tested, the hook runs no confirm checks); exact plan {tot['plan_exact']} of {tot['plan_checked']} checked",
            f"- **noticed with the wrong fix {tot['noticed_wrong_fix']}** (a plan about the right thing from another playbook; never counted as caught)",
            f"- **missed {tot['missed']}** (the Tentacle saw the line or state, Kora did not plan) and **unseen {tot['unseen']}** (not one expected line reached the Tentacle's events)",
            f"- wrong playbook {tot['wrong_playbook']}; blind {tot['blind']} (no collector reads it); not testable {tot['not_testable']}; masked {tot['masked']}; Tentacle died {tot['tentacle_died']}; no score {tot['no_score']}; not run {tot['not_run']}; other {tot['tentacle_failed'] + tot['invalid_run'] + tot['bad_name']}",
            f"- expected quiet: {tot['quiet_runs']} quiet, {tot['false_alarm_runs']} false alarms ({tot['false_alarm_plans']} plans)",
            f"- start-up plans (before the injection, not counted above): {tot['startup_plans']}",
            f"- gaps (Kora has no playbook): {tot['gap_scenarios']}, she planned something about the fault for {tot['gap_noticed']}",
            f"- runner noise plans (the runner's own failing units, listed by exact name in `forge/runner_noise.json`, left out of everything above): {tot['runner_noise_plans']}"]
    out += ["",
            "| expected playbook | runs | caught | noticed, wrong fix | wrong playbook | missed | unseen | exact plan | record-only | ready | extra plans | start-up plans | median s to plan |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in t["by_playbook"]:
        if r["playbook"] == "none":
            out.append(f"| none (must stay quiet) | {r['runs']} | quiet {r['quiet']} | | | false alarm {r['false_alarm']} ({r['false_alarm_plans']} plans) | | | | | | {r['startup_plans']} | |")
            continue
        plan = f"{r['plan_exact']}/{r['plan_checked']}" if r["plan_checked"] else ""
        med = "" if r["median_time_to_detect_s"] is None else r["median_time_to_detect_s"]
        out.append(f"| `{r['playbook']}` | {r['runs']} | {r['caught']} | {r['noticed_wrong_fix']} | {r['wrong_playbook']} | {r['missed']} | {r['unseen']} | {plan} | {r['record_only']} | "
                   f"not tested | {r['extra_plans']} | {r['startup_plans']} | {med} |")
    if t["gaps"]:
        out += ["", "**Gaps: scenarios whose fault Kora has no playbook for** (not counted as caught or missed)", "",
                "| scenario | playbook it would need | what Kora planned |", "|---|---|---|"]
        for g in t["gaps"]:
            said = ", ".join(f"{k} x{v}" for k, v in g["noticed"].items()) or "nothing"
            out.append(f"| {g['scenario']} | `{g['wanted_playbook']}` | {said} |")
    if t.get("triage"):
        out += ["", "**Misses and wrong fixes: which side is wrong**", "", "| scenario | outcome | side | why |", "|---|---|---|---|"]
        for x in t["triage"]:
            out.append(f"| {x['scenario']} | {x['outcome']} | {x['side']} | {x['note']} |")
    if t["not_scored"]:
        out += ["", "**Not scored, and why**", ""]
        for n in t["not_scored"]:
            ids = ", ".join(n["scenarios"][:12]) + (f" and {len(n['scenarios']) - 12} more" if len(n["scenarios"]) > 12 else "")
            out.append(f"- {n['outcome']}: {n['reason']} ({len(n['scenarios'])}): {ids}")
    if t.get("unplanned"):
        out += ["", f"Scored but not in the planned list: {', '.join(t['unplanned'])}"]
    return "\n".join(out) + "\n"


def cmd_table(a):
    scores = []
    for p in sorted(Path(a.indir).rglob("score.json")):
        d = read_json(p)
        if isinstance(d, dict) and d.get("format") == SCORE_FORMAT:
            scores.append(d)
    planned = None
    if a.planned:
        raw = read_json(a.planned)
        planned = [str(x) for x in raw] if isinstance(raw, list) else None
        if planned is None:
            print(f"table: {a.planned} is not a JSON list of scenario ids; no_score cannot be checked", file=sys.stderr)
            return 1
    if not scores and not planned:
        print("table: no score.json files found: nothing was scored", file=sys.stderr)
        return 1
    meta = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "flynnos_repo": a.flynnos_repo, "flynnos_sha": a.flynnos_sha, "flynnos_source": a.flynnos_source,
            "run_id": os.environ.get("GITHUB_RUN_ID", ""), "event": os.environ.get("GITHUB_EVENT_NAME", ""),
            "run_url": (f"{os.environ.get('GITHUB_SERVER_URL', '')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/"
                        f"{os.environ.get('GITHUB_RUN_ID', '')}") if os.environ.get("GITHUB_RUN_ID") else ""}
    table = aggregate(scores, meta, planned)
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
    t.add_argument("--planned", default="", help="JSON list of the scenario ids that were planned; one with no score is no_score")
    a = ap.parse_args(argv)
    return {"names": cmd_names, "one": cmd_one, "table": cmd_table}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
