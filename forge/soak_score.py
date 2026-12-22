"""Score a soak run (FT-1379 step 2): quiet, our own work, slow fill, sawtooth.

    python3 -m forge.soak_score --in soak-bundle --out soak-out --flynnos-sha SHA

Reads soak-bundle/soak-timeline.jsonl (harness/soak.sh) and soak-bundle/tentacle.jsonl (the Tentacle's
own --out file) and writes soak-score.json and soak-score.md. Format: docs/soak.md.

Rules, in the lab scorer's spirit and never loosened to look good:
- A plan about the runner's own failing units (forge/runner_noise.json) is runner noise, counted apart.
- Plans before the warm-up ends are start-up plans, in their own number.
- Each piece of our own routine work has a window from its start to 120 s after its end. A plan inside
  one is a false alarm of that piece. A plan about the two disks is not.
- The quiet check: every other plan after the warm-up is a false alarm of the quiet machine.
- Slow fill: a disk_filling_trend plan about /mnt/pg-slowfill. Caught, missed (the Tentacle sampled that
  disk and said nothing) or unseen (it never sampled it).
- Sawtooth: a disk_filling_trend plan about /mnt/pg-sawtooth is a false alarm; a plan that fills and
  empties every 10 minutes is not filling up.
Python standard library only. No secret is read.
"""
import argparse
import json
import os
import sys
from collections import Counter, OrderedDict
from pathlib import Path

from forge import lab_score as L

SCHEMA = 1
FORMAT = "kora-proving-ground-soak-score"
GRACE_MS = 120_000
WARMUP_MIN = 10
SILENT_MIN = 10   # a Tentacle whose last sign of life is older than this at the stop went silent
SLOW = "/mnt/pg-slowfill"
SAW = "/mnt/pg-sawtooth"
TREND = "disk_filling_trend"


def utc_ms(text):
    return L.parse_utc_ms(text)


def read_lines(path):
    out = []
    try:
        for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    except OSError:
        return None
    return out


def about(plan, mount):
    """Is this plan about that mount? Its trigger text or an action argument names it."""
    trig = plan.get("trigger") or {}
    text = " ".join([str(trig.get("message", "")), str(trig.get("unit", ""))] +
                    [str(v) for v in (trig.get("fields") or {}).values()] +
                    [a for s in plan.get("actions") or [] for a in map(str, s.get("args", []))])
    return mount in text


def sample_count_of(events, mount):
    return sum(1 for e in events if (e.get("fields") or {}).get("mount") == mount and (e.get("fields") or {}).get("sample") == "disk")


def last_sign_of_life(path, events, plans):
    """The latest time (ms) of any event, plan or heartbeat that carries one; None when none does."""
    times = [e.get("time_ms") for e in events] + [(w.get("trigger") or {}).get("time_ms", w.get("at_ms")) for w in plans]
    for obj in read_lines(path) or []:
        if isinstance(obj, dict) and obj.get("kind") == "heartbeat":
            times.append(obj.get("time_ms", obj.get("at_ms")))
            times.append((obj.get("heartbeat") or {}).get("time_ms") if isinstance(obj.get("heartbeat"), dict) else None)
    times = [t for t in times if isinstance(t, (int, float))]
    return max(times) if times else None


def score(bundle, flynnos_sha="", noise=None):
    bundle = Path(bundle)
    noise = L.load_noise() if noise is None else noise
    timeline = read_lines(bundle / "soak-timeline.jsonl")
    loaded = L.load_tentacle(bundle / "tentacle.jsonl")
    doc = OrderedDict(schema=SCHEMA, format=FORMAT, flynnos_sha=flynnos_sha)
    if not timeline or loaded is None:
        doc["outcome"] = "invalid_run"
        doc["reason"] = "no soak-timeline.jsonl or no tentacle.jsonl in the bundle"
        return doc
    events, plans, beats, bad = loaded
    start = next((utc_ms(t["at_utc"]) for t in timeline if t.get("kind") == "start"), None)
    end = next((utc_ms(t["at_utc"]) for t in timeline if t.get("kind") == "end"), None)
    stop = next((utc_ms(t["at_utc"]) for t in timeline if t.get("kind") == "stop"), end)
    if start is None or stop is None:
        doc["outcome"] = "invalid_run"
        doc["reason"] = "the timeline has no start or stop"
        return doc
    meta = next((t for t in timeline if t.get("kind") == "start"), {})
    warm_end = start + WARMUP_MIN * 60_000
    # our own pieces of work, with windows
    pieces, open_ = [], {}
    for t in timeline:
        if t.get("kind") == "work_start":
            open_[t["name"]] = utc_ms(t["at_utc"])
        elif t.get("kind") == "work_end" and t.get("name") in open_:
            a = open_.pop(t["name"])
            pieces.append(OrderedDict(name=t["name"], start_ms=a, end_ms=utc_ms(t["at_utc"]), ran=t.get("ran", True) is not False))
    fill_start = next((utc_ms(t["at_utc"]) for t in timeline if t.get("kind") == "phase" and t.get("name") == "slowfill_start"), warm_end)

    real, noise_n, novel = [], 0, 0
    for w in plans:
        pb = str(w.get("playbook", ""))
        trig = w.get("trigger") or {}
        when = trig.get("time_ms", w.get("at_ms", 0))
        if str(trig.get("unit", "")) in noise:
            noise_n += 1
            continue
        if pb == L.NOVEL:
            novel += 1
            continue
        real.append((pb, when, w))
    startup = [p for p in real if p[1] < warm_end]
    after = [p for p in real if p[1] >= warm_end]
    # Once the run has stopped the harness must have written both state files; a missing one is unknown, so it counts as died.
    has_stop = any(t.get("kind") == "stop" for t in timeline)
    alive_f, clean_f = bundle / "extra" / "tentacle.alive_at_stop", bundle / "extra" / "tentacle.exited_cleanly"
    state_missing = has_stop and not (alive_f.exists() and clean_f.exists())
    killed = clean_f.read_text().strip() == "false" if clean_f.exists() else False
    died = alive_f.read_text().strip() == "dead" if alive_f.exists() else False
    died = died or state_missing
    doc["minutes"] = meta.get("minutes")
    # a dead, silent or cut-short run must never score "quiet" (a Tentacle that said nothing is not a quiet one)
    why = []
    if not events:
        why.append("the Tentacle wrote no events")
    if beats == 0:
        why.append("the Tentacle sent no heartbeats")
    if died or killed:
        why.append("the Tentacle died or had to be killed" + (" (no record of its state at stop)" if state_missing else ""))
    last = last_sign_of_life(bundle / "tentacle.jsonl", events, plans)
    if last is not None and stop - last > SILENT_MIN * 60_000:
        why.append(f"the Tentacle went silent {round((stop - last) / 60_000, 1)} minutes before the stop")
    want = meta.get("minutes")
    if isinstance(want, (int, float)) and want > 0 and (stop - start) / 60_000 < 0.9 * want:
        why.append(f"the run lasted {round((stop - start) / 60_000, 1)} of {want} minutes")
    if sample_count_of(events, SLOW) == 0 and sample_count_of(events, SAW) == 0:
        why.append("the Tentacle never sampled either soak disk")
    if why:
        doc["outcome"] = "invalid_run"
        doc["reason"] = "; ".join(why)
        return doc
    doc["tentacle"] = OrderedDict(version=str(meta.get("version", ""))[:40], events=len(events), plans=len(plans),
                                  heartbeats=beats, unreadable_lines=bad, died=died, had_to_be_killed=killed)
    doc["runner_noise_plans"] = noise_n
    doc["startup_plans"] = len(startup)
    doc["startup_playbooks"] = dict(Counter(p[0] for p in startup))

    def sample_count(mount):
        return sum(1 for e in events if (e.get("fields") or {}).get("mount") == mount and (e.get("fields") or {}).get("sample") == "disk")

    # slow fill
    slow = [p for p in after if p[0] == TREND and about(p[2], SLOW)]
    sf = OrderedDict(mount=SLOW, samples=sample_count(SLOW))
    if slow:
        first = min(slow, key=lambda p: p[1])
        sf.update(outcome="caught", minutes_after_fill_start=round((first[1] - fill_start) / 60_000, 1),
                  actions=[L.step_text(s) for s in first[2].get("actions") or []])
    elif sf["samples"] == 0:
        sf.update(outcome="unseen", reason="the Tentacle never sampled this disk")
    else:
        sf.update(outcome="missed", reason="the disk was sampled and filled on a straight line, no trend plan")
    if died or killed:
        sf.setdefault("note", "the Tentacle died or had to be killed; read with care")
    doc["slowfill"] = sf
    # sawtooth
    saw = [p for p in after if p[0] == TREND and about(p[2], SAW)]
    sw = OrderedDict(mount=SAW, samples=sample_count(SAW), trend_plans=len(saw))
    sw["outcome"] = "false_alarm" if saw else ("unseen" if sw["samples"] == 0 else "quiet")
    doc["sawtooth"] = sw
    # trend plans not about either disk (for example the runner's own disks) are quiet-machine plans
    owned = set()
    works = []
    for pc in pieces:
        lo, hi = pc["start_ms"], pc["end_ms"] + GRACE_MS
        if not pc["ran"]:   # the work itself failed (for example apt could not install): it proves nothing
            works.append(OrderedDict(name=pc["name"], at_min=round((lo - start) / 60_000, 1), outcome="not_run", plans={}))
            continue
        hit = [p for p in after if lo <= p[1] <= hi and not (p[0] == TREND and (about(p[2], SLOW) or about(p[2], SAW)))]
        owned.update(id(p) for p in hit)
        works.append(OrderedDict(name=pc["name"], at_min=round((lo - start) / 60_000, 1),
                                 outcome="false_alarm" if hit else "quiet", plans=dict(Counter(p[0] for p in hit))))
    doc["own_work"] = works
    rest = [p for p in after if id(p) not in owned and not (p[0] == TREND and (about(p[2], SLOW) or about(p[2], SAW)))]
    doc["quiet"] = OrderedDict(outcome="false_alarm" if rest else "quiet", plans=len(rest),
                               playbooks=dict(Counter(p[0] for p in rest)),
                               at_min=sorted(round((p[1] - start) / 60_000, 1) for p in rest)[:20])
    doc["totals"] = OrderedDict(
        quiet_false_alarm_plans=len(rest),
        own_work_pieces=len(works),
        own_work_false_alarm_pieces=sum(1 for w in works if w["outcome"] == "false_alarm"),
        own_work_not_run_pieces=sum(1 for w in works if w["outcome"] == "not_run"),
        slowfill=sf["outcome"], sawtooth=sw["outcome"],
        startup_plans=len(startup), runner_noise_plans=noise_n)
    doc["outcome"] = "scored"
    return doc


def render(d):
    if d.get("outcome") != "scored":
        return f"### Soak: not scored ({d.get('reason', '')})\n"
    t = d["totals"]
    out = [f"### Soak: the real Tentacle on a quiet machine for {d.get('minutes')} minutes",
           "",
           f"flynnos `{(d.get('flynnos_sha') or 'unknown')[:12]}`, {d['tentacle']['version']}. Plans in the first 10 minutes are start-up plans.",
           "",
           f"- **quiet machine:** {'quiet' if not t['quiet_false_alarm_plans'] else str(t['quiet_false_alarm_plans']) + ' false-alarm plans ' + str(d['quiet']['playbooks'])}",
           f"- **our own work:** {sum(1 for w in d['own_work'] if w['outcome'] == 'quiet')} of {t['own_work_pieces']} pieces quiet" + (f" ({t['own_work_not_run_pieces']} not run)" if t['own_work_not_run_pieces'] else ""),
           f"- **slow fill:** {d['slowfill']['outcome']}" + (f" ({d['slowfill']['minutes_after_fill_start']} min after the fill started)" if d['slowfill']['outcome'] == 'caught' else f" ({d['slowfill'].get('reason', '')})"),
           f"- **sawtooth:** {d['sawtooth']['outcome']} ({d['sawtooth']['trend_plans']} trend plans)",
           f"- start-up plans {t['startup_plans']}; runner noise plans {t['runner_noise_plans']} (left out of the above)",
           ""]
    if d["own_work"]:
        out += ["| piece of our own work | minute | outcome | plans |", "|---|---:|---|---|"]
        out += [f"| {w['name']} | {w['at_min']} | {w['outcome']} | {w['plans'] or ''} |" for w in d["own_work"]]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in", dest="indir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--flynnos-sha", default="")
    a = ap.parse_args(argv)
    d = score(a.indir, a.flynnos_sha)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "soak-score.json").write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    md = render(d)
    (out / "soak-score.md").write_text(md, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    print(md)
    return 0 if d.get("outcome") == "scored" else 1


if __name__ == "__main__":
    sys.exit(main())
