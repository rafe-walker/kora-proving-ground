#!/usr/bin/env bash
# Target: a hosted runner running a real Home Assistant core container and a
# Mosquitto broker, with a generated config (see payloads/ha/stack.sh).
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info.

# shellcheck source=target-runner.sh
source "$PG_HARNESS/target-runner.sh"
# Keep the runner's own setup under another name and add the stack on top.
# shellcheck disable=SC2294
eval "runner_$(declare -f t_up)"

t_up() {
  runner_t_up
  log "target: Home Assistant core and Mosquitto in Docker"
  PG_STEP_CAP=900 t_run "/opt/pg/harness/payloads/ha/stack.sh setup" || die "the Home Assistant stack did not come up"
}

t_info() {
  printf '{"kind":"ha","arch":"%s","ha_image":"ghcr.io/home-assistant/home-assistant:2026.11.3@sha256:24e541dd","mosquitto_image":"eclipse-mosquitto:2.0.22@sha256:81a6193a"}' "$(uname -m)"
}
