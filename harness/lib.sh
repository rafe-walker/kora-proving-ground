#!/usr/bin/env bash
# Shared helpers for the harness. Source this; do not run it.
# Needs: set -euo pipefail in the caller.

export PG_REMOTE_HOME=/opt/pg
export PG_REMOTE_OUT=/var/tmp/pg-bundle

log() { printf '[pg %s] %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }
die() {
  log "FATAL: $*"
  exit 1
}
now_utc() { date -u +%Y-%m-%dT%H:%M:%S.%3NZ; }

# Scenario fields, read from the catalogue.
sc() { python3 "$PG_HARNESS/scenario.py" "$@"; }

# Run each step of a phase on the target, in order, each with a time cap.
# Returns non-zero at the first failing step. While PG_DEADLINE (epoch seconds)
# is set, inject steps are also capped by the time left before it; running out
# of time returns 124, like timeout(1).
run_steps() { # id phase
  local id=$1 phase=$2 step n=0 cap left rc
  while IFS= read -r -d '' step; do
    n=$((n + 1))
    cap=${PG_STEP_CAP:-300}
    if [[ $phase == inject && ${PG_DEADLINE:-0} -gt 0 ]]; then
      left=$((PG_DEADLINE - $(date +%s)))
      if [[ $left -le 0 ]]; then
        log "$phase step $n not started: the time limit is used up"
        return 124
      fi
      [[ $left -ge $cap ]] || cap=$left
    fi
    log "$phase step $n (cap ${cap}s)"
    rc=0
    PG_STEP_CAP=$cap t_run "$step" || rc=$?
    if [[ $rc -ne 0 ]]; then
      log "$phase step $n failed (status $rc)"
      return "$rc"
    fi
  done < <(sc steps "$id" "$phase")
}
