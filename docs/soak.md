# The soak (FT-1379 step 2)

One GitHub runner, the real Tentacle in warn mode writing to a file, for 60 to 300 minutes (default 130).
Nothing is broken on purpose. It answers four questions the fault scenarios cannot:

| question | how it is run | what counts |
|---|---|---|
| Does a quiet machine stay quiet? | nothing happens | any plan after the 10-minute warm-up that is not about our own work or the two disks is a false alarm |
| Does our own work stay quiet? | every 15 minutes from minute 15, one piece in turn: apt install and remove, a one-off job that finishes, a stand-in for the Tentacle's own update (a service restart), a drive unmounted on purpose for 20 s | a plan inside a piece's window (start to end + 120 s) is that piece's false alarm |
| Is a slow fill reported? | `/mnt/pg-slowfill` climbs on a straight line from 35% to 88% (as the Tentacle measures it, so it never reaches the 95% line) | a `disk_filling_trend` plan about it is caught; sampled with no plan is missed; never sampled is unseen |
| Is a sawtooth left alone? | `/mnt/pg-sawtooth` ramps 35% to 85% and is emptied every 10 minutes | any `disk_filling_trend` plan about it is a false alarm |

Rules, never loosened to look good: plans about the runner's own failing units (`forge/runner_noise.json`) and
`new_template` findings are counted apart; plans before the warm-up ends are start-up plans; a plan about
the two soak disks is judged only by the slow fill and sawtooth rules, never as a quiet-machine plan.

## Files

- `harness/soak.sh DIR MINUTES TENTACLE_BIN` runs it. It writes `DIR/tentacle.jsonl`, `DIR/soak-timeline.jsonl`
  (one JSON line per step: `kind` start, phase, fill, work_start, work_end, stop, end; `at_utc`) and `DIR/extra/*`.
- `forge/soak_score.py --in DIR --out OUT --flynnos-sha SHA` writes `soak-score.json` and `soak-score.md`.
- `.github/workflows/soak.yml` runs both (dispatch, or daily 09:41 UTC) and uploads `soak-score` and `soak-bundle`.

## soak-score.json (format `kora-proving-ground-soak-score`, schema 1)

`outcome` is `scored` or `invalid_run`. A dead, silent or cut-short run is never scored "quiet": it is `invalid_run`
with a `reason` (joined with `; `) when any of these holds: the Tentacle wrote no events; it sent no heartbeats; it
died or had to be killed, or `extra/tentacle.alive_at_stop` / `extra/tentacle.exited_cleanly` is missing after the stop
(unknown counts as died); its last event, plan or heartbeat is more than 10 minutes before the stop (it went silent);
the run lasted under 90% of its `minutes`; or neither soak disk was ever sampled. The timeline or `tentacle.jsonl` missing
is also `invalid_run`. When scored: `minutes`, `tentacle` (version, events, plans, heartbeats,
died, had_to_be_killed), `startup_plans`, `startup_playbooks`, `runner_noise_plans`, `slowfill`
(`outcome` caught/missed/unseen, `samples`, `minutes_after_fill_start`, `actions`), `sawtooth`
(`outcome` quiet/false_alarm/unseen, `samples`, `trend_plans`), `own_work` (list of `name`, `at_min`,
`outcome` quiet/false_alarm/not_run, `plans`), `quiet` (`outcome`, `plans`, `playbooks`, `at_min`) and `totals`.

A piece of our own work whose command failed (apt update, install or remove; `systemd-run` returning non-zero; a failed
`umount` or remount) is marked `"ran":false` on its `work_end` and scored `not_run`: it proves nothing, so it is never
`quiet`. `totals.own_work_not_run_pieces` counts them.

## Limits worth knowing

- The Tentacle's trend needs 6 points ten minutes apart, so the fill needs at least an hour of ramp: the default 130 minutes gives it 100. A trial of 70 minutes cannot catch it and says missed.
- Disk percentages come from `df` on loop-mounted images of 300 MB; the Tentacle's `metrics` collector samples every 60 s.
- Own work is a stand-in: the update is a restart of a stand-in service, not the real self-update.
- A GitHub runner is not a quiet machine in every way: some background units fail on their own (runner noise).

## Daily numbers into FlynnOS: what the importer would need (not changed here)

The importer reads `forge-score.json` (format `kora-proving-ground-score`). It would need to also read the
`soak-score` artifact of the latest `soak` run and show: quiet false-alarm plans, own-work pieces quiet of total,
slow-fill outcome, sawtooth outcome, start-up plans. Those are the `totals` object. It needs no change to the
existing score; a second reader keyed on `format` is enough.
