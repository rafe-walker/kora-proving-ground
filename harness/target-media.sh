#!/usr/bin/env bash
# Target: the media stack on the hosted runner (ubuntu-24.04): Jellyfin, Sonarr,
# Radarr, Prowlarr, Bazarr, FlareSolverr, and qBittorrent behind Gluetun, whose
# WireGuard tunnel ends in a local WireGuard server container (no VPN account).
# Library drives are loop-mounted ext4 under /mnt/pg-media, filled with generated
# test patterns. See harness/payloads/media/stack.sh for the wiring.
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info.

# shellcheck source=target-runner.sh
source "$PG_HARNESS/target-runner.sh"

# Keep the runner target's functions under new names and build on them.
eval "runner_$(declare -f t_up)"
eval "runner_$(declare -f t_fetch)"

PG_MEDIA_STACK=$PG_REMOTE_HOME/harness/payloads/media/stack.sh

t_up() {
  PG_PACKAGES="${PG_PACKAGES:-} sqlite3 jq"
  export PG_PACKAGES
  runner_t_up
  log "target: the media stack on the runner"
  # Pulling, generating media and configuring every app takes a while.
  PG_STEP_CAP=1500 t_run "$PG_MEDIA_STACK up"
}

t_fetch() { # remote dir -> local dir
  t_run "$PG_MEDIA_STACK collect $1" || log "media log collection failed"
  runner_t_fetch "$@"
}

t_down() { t_run "$PG_MEDIA_STACK down" >/dev/null 2>&1 || true; }

t_info() {
  sudo python3 - <<'PY'
import json, platform
images = {}
try:
    for line in open("/var/tmp/pg-media/state/images.txt"):
        tag, digest = line.split()
        images[tag] = digest
except OSError:
    pass
print(json.dumps({"kind": "media", "arch": platform.machine(), "images": images}), end="")
PY
}
