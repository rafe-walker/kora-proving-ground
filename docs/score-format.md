# Score format, schema 1

The Proving Ground scores itself: the `scenarios` workflow runs the **real Tentacle** (built
from the flynnos commit under test) in warn mode inside each scenario, then compares what it
planned with the truth. This file says what is written, where, and how to read it. It is the
contract for anything that imports the numbers (the Forge digest importer, Kora).

## Where

| What | Where | Kept |
|---|---|---|
| `score.json` for one scenario | inside the bundle (`bundle-<id>`) and alone as the artifact `score-<id>` | 14 / 30 days |
| `forge-score.json` and `forge-score.md` for a whole run | the artifact `forge-score` of the `scenarios` workflow run | 30 days |
| the same table, as text | the run's job summary (the `score` job) | with the run |
| the playbooks that exist at the commit under test | the artifact `score-in` (`playbooks.json`) | 7 days |

The `scenarios` workflow runs once a day (the whole catalogue, the head of flynnos main), every
3 hours (about 6 scenarios) and by hand. Only a whole-catalogue run is a complete exam: the
`forge-score.json` of a sampled run holds only the sampled scenarios (`totals.scenarios` says how many).

## The rules of the exam

- The Tentacle runs as `tentacle --config <bundle>/extra/tentacle.toml --mode warn --out FILE`.
  The config is the one a real device has, written by `harness/collector.sh`: device id `pg`,
  the roles the scenario names (`tentacle_roles` in the scenario; a `pikvm-*` scenario is a
  `pikvm`, a `media` target a `media_server` with a `media_drive`), and the **Docker collector
  switched on wherever Docker runs on the target** (it is off by default). A real device reaches
  Docker through a read-only events proxy; here the Tentacle runs as root and reads the socket
  directly, which is the one difference. Everything else is the default.
  **The device roles are given by the harness, not found by the Tentacle**: a real device has its
  roles in its own config, set at install. A role-gated playbook (`kvmd_down` needs `pikvm`,
  `usb_drive_dropped` needs `media_drive`) can therefore only be tested here because the harness
  says so; a wrong role in a scenario is a wrong test, not a Kora fault. The binary is built with `cargo build --release --locked -p tentacle`
  from the flynnos commit under test (`flynnos.sha`), once per architecture.
- A scenario expects a **real playbook name**, `none` (no plan may follow) or `gap` (Kora has
  no playbook for this fault: `wanted_playbook` says what it would need). A name that does not
  exist in kora-core at the commit under test fails the `names-check` job and the scenario
  is scored `bad_name`. Nothing is ever renamed to make a run pass.
- A plan **counts** when its trigger event falls between the injection and 120 s after the
  repair ends (the same rule as `crates/kora/src/lab/mod.rs`). `new_template` is a signal,
  never a detection.
- The **expected plan** is the exact list of steps, `verb` or `verb:arg:arg` (kora-core's
  own notation). A `*` stands for any one argument; a verb is never a wildcard. A restart of
  `memory` fails a plan that expects `restart_unit:pg-oom`.
- **Warm-up.** The Tentacle starts at least 60 s before the injection (`PG_TENTACLE_WARMUP`), so
  its start-up plans are over before the fault and cannot use up a playbook's cooldown.
- A scenario the Tentacle could not run in is `not_run` with the reason, never a silent skip.
- **Blind is not missed.** The scorer reads the collectors from the Tentacle's own start line
  (`extra/tentacle.err`) and compares them with the sources the fault writes to. A scenario
  whose fault only shows in a source nothing collects (`file`: a plain log file; `app` when the
  apps collector is off) is `blind`, reported apart, never `missed`.

## Reading the numbers

- **Start-up plans.** A Tentacle that has just started scans everything once, so the first
  seconds often hold plans (for example `collector_stalled`, `security_updates_waiting`)
  before the fault is injected. They have their own column (`startup_plans`) and are **not**
  false alarms: a quiet scenario is `false_alarm` only for a plan from the injection on.
  They are still a finding about the Tentacle (FT-1385), just not about the scenario.
- **`ready` is mostly false, and that is the hook, not Kora.** `plan_ready` is kora-core's `ready()`:
  nothing blocked and every confirm check `passed`. In the `--out` hook the checks are not run
  (their outcome is `not_run`: no live device state to ask), so a plan can only be ready when it has
  no check or one that needs nothing. In the 23-scenario reruns every non-ready plan had `not_run`
  checks and none had a failed one. The table prints `ready: not tested`; the count of plans that needed no live check is kept in `forge-score.json` as `no_confirm_check`. Never read it as "would act" or "would not act".
- **`hints` are best effort.** The Tentacle scrubs what it records (addresses, names), so a
  hint that holds an address can never match. `unseen` is a lead, not proof the line was lost.
- **One run is one sample.** Detectors that need minutes or hours of samples (trends, silence)
  cannot fire in a scenario that lasts 30 seconds; they are the second step of FT-1379.

## score.json (one scenario)

```json
{
  "schema": 1,
  "format": "kora-proving-ground-score",
  "scenario_id": "oom-kill-stress-ng",
  "category": "memory",
  "target": "runner",
  "flynnos_sha": "40 hex characters",
  "flynnos_source": "main | pin | ref",
  "run_status": "ok",
  "run_error": "",
  "expected": { "playbook": "oom_kill", "wanted_playbook": null, "plan": ["record:oom_kill"] },
  "tentacle": {
    "state": "ran | not_run | failed",
    "reason": "why, when it did not run",
    "version": "tentacle 0.3.28",
    "events": 120, "events_in_window": 14, "plans": 2, "heartbeats": 1, "unreadable_lines": 0
  },
  "outcome": "caught",
  "reason": "",
  "hints": { "of": 2, "seen": 2, "unseen": [] },
  "plans": [ { "playbook": "oom_kill", "rel_s": 4.2, "mode": "warn", "ready": true,
               "actions": ["record:oom_kill"], "blocked": [] } ],
  "time_to_detect_s": 4.2,
  "plan_exact": true,
  "plan_ready": true,
  "extra_plans": 0,
  "false_alarms": 0
}
```

`outcome` is one of:

| outcome | meaning |
|---|---|
| `caught` | a plan of the expected playbook inside the window. `plan_exact` is true, false, or null when the scenario names no plan; `plan_got` holds the first plan's steps when it differs. `plan_ready` is kora-core's `ready()` (nothing blocked, every confirm check passed) for at least one such plan |
| `wrong_playbook` | plans in the window, none of the expected playbook (`extra_playbooks` names them) |
| `missed` | no plan in the window (`new_template` does not count), and the Tentacle saw at least one expected line (or the scenario has no line to look for) |
| `quiet` / `false_alarm` | for `none` scenarios: no plan at all / at least one (`false_alarm_playbooks`) |
| `gap_noticed` / `gap_silent` | for `gap` scenarios: she planned something in the window (`noticed_playbooks`) / nothing. Never counted as caught or missed |
| `noticed_wrong_fix` | no plan of the expected playbook, but a plan about the right thing (a playbook the scenario lists in `related_playbooks`, with `related_target` in its arguments) from another playbook. Reported on its own, **never counted as caught** |
| `unseen` | no plan, and not one of the scenario's expected log lines is in the Tentacle's events. Shown next to `missed`, because "never got the line" and "got it and did nothing" are different bugs |
| `not_testable` | the scenario says (`untestable`) the real Tentacle cannot watch it live; `reason` is the scenario's own |
| `blind` | no collector the Tentacle started reads the source the fault writes to (`sources.no_collector`); not Kora's miss |
| `masked` | the expected playbook was already planned during the warm-up and nothing came in the window, so its cooldown may have hidden the fault |
| `tentacle_died` | the Tentacle was not running at the end (`alive_at_stop` false) or had to be killed because it did not stop when asked (`exited_cleanly` false) and the run would have been a miss or "quiet"; a plan it made before dying still counts |
| `no_score` | (table only) the scenario was planned but no `score.json` came back |
| `not_run` | the Tentacle did not run here; `reason` says why (haos target, binary cannot run on the target, build failed...) |
| `tentacle_failed` | it started and then wrote nothing and died (`extra/tentacle.err` in the bundle) |
| `invalid_run` | the scenario's own inject/setup/collect failed, so nothing can be said |
| `bad_name` | the expected playbook does not exist at the commit under test |

**Runner noise.** The GitHub runner has units that fail by themselves (its cloud disk: `systemd-fsck@...cloud-resource...` and its `.device` job). A plan whose trigger is one of the units in `forge/runner_noise.json`
(exact names only) is counted in `runner_noise_plans`, left out of `plans` scoring, `extra_plans`, `gap_noticed` and false alarms, and its total is in the table headline.

**Triage.** A scenario may carry `triage = { side, note }` (`playbook`, `scenario` or `tentacle`): who is wrong when it misses. It is copied into `score.json` and listed in the table under "which side is wrong".

Other fields: `false_alarms` is, for `none` scenarios, the number of plans from the injection on
(0 for the rest); `startup_plans` is the number before the injection; `plan_record_only` is true
when the exact plan only records (it does nothing); `sources` lists what the fault writes to and
what had a collector; `run_error` is not copied (it can hold raw output); `extra_plans` counts plans of other playbooks in the window while the
expected one was caught; `hints` says how many of the scenario's expected log lines the
Tentacle's events held, so "never collected the line" and "collected it, no playbook fired"
can be told apart; `careful` is true when the run status was not `ok` (for example
`time_limit`) and the result should be read with care.

## forge-score.json (one run)

```json
{
  "schema": 1,
  "format": "kora-proving-ground-score-table",
  "generated_utc": "2026-12-21T20:00:00Z",
  "flynnos": { "repo": "owner/name", "sha": "40 hex", "source": "main" },
  "run": { "id": "123", "url": "https://github.com/.../actions/runs/123", "event": "schedule" },
  "totals": { "scenarios": 190, "runs": 70, "caught": 0, "wrong_playbook": 0, "missed": 0,
             "plan_checked": 0, "plan_exact": 0, "false_alarm_plans": 0,
             "quiet_runs": 0, "false_alarm_runs": 0, "gap_scenarios": 99, "gap_noticed": 0, "not_scored": 0 },
  "by_playbook": [ { "playbook": "oom_kill", "runs": 1, "caught": 1, "wrong_playbook": 0, "missed": 0,
                     "quiet": 0, "false_alarm": 0, "plan_checked": 1, "plan_exact": 1, "ready": 1,
                     "false_alarm_plans": 0, "extra_plans": 0, "not_scored": 0,
                     "median_time_to_detect_s": 4.2 } ],
  "gaps": [ { "scenario": "disk-fill-100", "wanted_playbook": "disk_full", "outcome": "gap_silent", "noticed": {} } ],
  "not_scored": [ { "reason": "not_run: haos target: ...", "scenarios": ["haos-core-killed-supervisor-logs"] } ],
  "scenarios": [ { "scenario_id": "oom-kill-stress-ng", "category": "memory", "target": "runner",
                   "outcome": "caught", "expected_playbook": "oom_kill", "plan_exact": true } ]
}
```

`by_playbook` has one row per expected playbook, plus a row `none` (the scenarios that must
stay quiet: `quiet`, `false_alarm`, and `false_alarm_plans`). `runs` counts only scored
runs; `not_scored` on a row counts the runs of that playbook that were not scored.
The headline numbers are in `totals`: **caught / runs** is the detection rate on real
playbooks, **plan_exact / plan_checked** is how often her fix had the right verb and target.
Additive changes keep `schema: 1`; anything that renames or removes a field raises it.

## Truth additions (bundle schema stays 1)

`truth.json` gains `expected_playbook_wanted` (the name a `gap` scenario would need, else
null) and `expected_plan` (the list of steps, else null). `expected_playbook` is a real name,
`none` or `gap`. Readers that only know the old fields keep working.
