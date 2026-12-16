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
# Returns non-zero at the first failing step.
run_steps() { # id phase
  local id=$1 phase=$2 step n=0
  while IFS= read -r -d '' step; do
    n=$((n + 1))
    log "$phase step $n"
    t_run "$step" || {
      log "$phase step $n failed"
      return 1
    }
  done < <(sc steps "$id" "$phase")
}
