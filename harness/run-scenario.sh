#!/usr/bin/env bash
# Drive one scenario: boot the target, start the collector, write the ground
# truth start, inject, wait, repair, collect, write the bundle.
#
#   harness/run-scenario.sh SCENARIO_ID
#
# The bundle lands in $PG_OUT/SCENARIO_ID (default ./bundle/SCENARIO_ID).
# Exit status is non-zero when the harness could not do its job; a scenario
# whose fault was injected and recorded counts as a success.
set -euo pipefail

PG_HARNESS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PG_ROOT=$(cd "$PG_HARNESS/.." && pwd)
export PG_HARNESS PG_ROOT
# shellcheck source=lib.sh
source "$PG_HARNESS/lib.sh"

id=${1:?usage: run-scenario.sh SCENARIO_ID}
bundle=${PG_OUT:-$PG_ROOT/bundle}/$id
mkdir -p "$bundle/extra"

target=$(sc get "$id" target)
hold=$(sc get "$id" hold_seconds)
baseline=$(sc get "$id" baseline_seconds)
time_limit=$(sc get "$id" time_limit_s)
PG_PACKAGES=$(python3 -c 'import sys,tomllib;print(" ".join(tomllib.load(open(sys.argv[1],"rb")).get("packages",[])))' "$PG_ROOT/scenarios/$id.toml")
export PG_PACKAGES

case $target in
runner | runner-arm) source "$PG_HARNESS/target-runner.sh" ;;
vm) source "$PG_HARNESS/target-vm.sh" ;;
ha) source "$PG_HARNESS/target-ha.sh" ;;
haos) source "$PG_HARNESS/target-haos.sh" ;;
vm-*) source "$PG_HARNESS/target-vm-distro.sh" ;;
container-*) source "$PG_HARNESS/target-container.sh" ;;
media) source "$PG_HARNESS/target-media.sh" ;;
*) die "unknown target $target" ;;
esac

PG_STATUS=ok
PG_ERROR=""
PG_T_START=""
PG_T_END=""
PG_T_REPAIR_END=""
collecting=0
injected=0
repaired=0
deadline=0

fail() { # status message
  PG_STATUS=$1
  PG_ERROR=$2
  log "problem: $1: $2"
}

# A target may run the collector its own way (t_collect); the default runs it on the target.
# shellcheck disable=SC2317,SC2329  # called from finish() too, which only runs from the EXIT trap
collector() { # start|stop
  if declare -F t_collect >/dev/null; then
    t_collect "$1"
  elif [[ $1 == start ]]; then
    t_run "PG_TENTACLE_BIN='${PG_TENTACLE_BIN}' PG_TENTACLE_ROLES='${PG_TENTACLE_ROLES:-}' $PG_REMOTE_HOME/harness/collector.sh start $PG_REMOTE_OUT"
  else
    t_run "$PG_REMOTE_HOME/harness/collector.sh stop $PG_REMOTE_OUT"
  fi
}

# shellcheck disable=SC2317,SC2329  # called from finish(), which only runs from the EXIT trap
do_repair() {
  [[ $repaired -eq 0 ]] || return 0
  repaired=1
  if [[ $injected -eq 1 ]]; then
    PG_T_END=$(now_utc)
    log "repairing"
    run_steps "$id" repair || fail repair_failed "a repair step failed"
    PG_T_REPAIR_END=$(now_utc)
    sleep 5 # let the recovery lines land in the logs
  fi
}

# shellcheck disable=SC2317,SC2329  # only runs from the EXIT trap below
finish() {
  local rc=$?
  set +e
  if [[ $rc -ne 0 && $PG_STATUS == ok ]]; then fail harness_error "harness exited with status $rc"; fi
  do_repair
  if [[ $collecting -eq 1 ]]; then
    collector stop
    # Fail closed: fetch into a staging dir outside the bundle, scrub it, and only
    # then move it in. If the scrub fails or the job dies first, nothing unscrubbed
    # is ever in $bundle (which the workflow uploads even after a failure).
    stage=$(mktemp -d)
    mkdir -p "$stage/extra"
    t_fetch "$PG_REMOTE_OUT" "$stage" || fail collect_failed "could not fetch the bundle from the target"
    if sc scrub "$stage" && cp -a "$stage/." "$bundle/"; then
      :
    else
      fail scrub_failed "the scrub failed; only truth.json, meta.json and extra/truth-start.json are published"
    fi
    rm -rf "$stage"
  fi
  PG_T_BUNDLE=$(now_utc)
  PG_TARGET_INFO=$(t_info 2>/dev/null)
  PG_ARCH=$(uname -m)
  export PG_STATUS PG_ERROR PG_T_START PG_T_END PG_T_REPAIR_END PG_T_BUNDLE PG_TARGET_INFO PG_ARCH
  PG_COLLECTOR=stub
  [[ -z ${TENTACLE_BIN:-} ]] || PG_COLLECTOR=tentacle
  export PG_COLLECTOR
  sc bundle "$id" "$bundle"
  t_down
  log "bundle: $bundle (status $PG_STATUS)"
  [[ $PG_STATUS == ok ]] && exit 0
  exit 1
}
trap finish EXIT

# TENTACLE_BIN is the hook for the real probe; the stub is used when it is unset.
PG_TENTACLE_BIN=${TENTACLE_BIN:-}
export PG_TENTACLE_BIN
PG_TENTACLE_ROLES=$(sc get "$id" tentacle_roles)
export PG_TENTACLE_ROLES
# The real Tentacle plans a few things as it starts (stalled collector, updates waiting, held packages),
# and a playbook that has just planned is on cooldown. Give it time to finish that before anything is
# broken, so a start-up plan is never mistaken for the fault or uses up the cooldown the fault needs.
warmup=0
if [[ -n $PG_TENTACLE_BIN ]]; then
  warmup=${PG_TENTACLE_WARMUP:-60}
  [[ $baseline -ge $warmup ]] || baseline=$warmup
  time_limit=$((time_limit + warmup))
fi

t_up
run_steps "$id" setup || {
  fail setup_failed "a setup step failed"
  exit 1
}

# The time limit covers the scenario itself (baseline, inject steps and hold), not the boot.
deadline=$(($(date +%s) + time_limit))

collector start
collecting=1
log "baseline for ${baseline}s"
sleep "$baseline"

# Ground truth, part one: written before anything is broken.
PG_T_START=$(now_utc)
printf '{"scenario_id":"%s","inject_start_utc":"%s"}\n' "$id" "$PG_T_START" >"$bundle/extra/truth-start.json"
injected=1
log "injecting"
PG_DEADLINE=$deadline
export PG_DEADLINE
inject_rc=0
run_steps "$id" inject || inject_rc=$?
unset PG_DEADLINE
if [[ $inject_rc -eq 0 ]]; then
  remaining=$((deadline - $(date +%s)))
  [[ $remaining -gt 0 ]] || remaining=0
  wait_s=$((hold < remaining ? hold : remaining))
  [[ $wait_s -ge $hold ]] || fail time_limit "time limit of ${time_limit}s reached before the hold finished"
  log "holding the fault for ${wait_s}s"
  sleep "$wait_s"
elif [[ $inject_rc -eq 124 ]]; then
  fail time_limit "an inject step hit the time limit of ${time_limit}s"
else
  fail inject_failed "an inject step failed"
fi
exit 0
