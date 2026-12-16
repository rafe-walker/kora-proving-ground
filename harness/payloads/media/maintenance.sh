#!/usr/bin/env bash
# A graceful maintenance run of the media server (design v2, section 6), rehearsed
# on the media-stack target. Every step logs to the journal with tag pg-maint.
#
#   maintenance.sh run [FAIL_SERVICE]   idle check, quiesce, "update" (pull the same
#                                       pinned tags and recreate), bring back in
#                                       dependency order with a check at each step,
#                                       resume. FAIL_SERVICE does not come back
#                                       (its config is broken by the "update"); the
#                                       run leaves it down and says so.
#   maintenance.sh rollback SERVICE     put the pre-update config back and recreate it
set -euo pipefail

# shellcheck source=env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env.sh"
S=$PGM_HOME/stack.sh
M=(python3 "$PGM_HOME/mapi.py")
SNAP=$PGM_ASIDE/maint-snapshot

say() { logger -t pg-maint "$*"; }
warn() { logger -p user.warning -t pg-maint "$*"; }
alert() { logger -p user.err -t pg-maint "$*"; }

running() { [[ $(docker inspect --format '{{.State.Running}}' "$1" 2>/dev/null) == true ]]; }

idle_check() {
  local playing io cpu
  playing=$(python3 - <<'PY'
import sys, os
sys.path.insert(0, os.environ["PGM_HOME"])
import mapi
try:
    s = mapi.JF().req("GET", "/Sessions?activeWithinSeconds=1800", timeout=10)
    print(sum(1 for x in s if x.get("NowPlayingItem")))
except Exception as exc:
    print("unknown")
PY
  )
  cpu=$(awk '/^some/ {split($3, a, "="); print a[2]}' /proc/pressure/cpu)
  io=$(awk '/^some/ {split($3, a, "="); print a[2]}' /proc/pressure/io)
  say "idle check: active playback sessions=$playing, cpu pressure avg60=$cpu, io pressure avg60=$io (window check skipped: rehearsal)"
}

CHECK_LIMIT=${PGM_CHECK_LIMIT:-75}

check_step() { # description, command... (retried for CHECK_LIMIT seconds)
  local what=$1 deadline=$((SECONDS + CHECK_LIMIT))
  shift
  while ((SECONDS < deadline)); do
    if timeout 15 "$@" >/dev/null 2>&1; then
      say "check passed: $what"
      return 0
    fi
    sleep 5
  done
  alert "check FAILED after ${CHECK_LIMIT}s: $what"
  return 1
}

run() {
  local fail=${1:-} before=() s failed=()
  export PGM_HOME
  say "maintenance run starting${fail:+ (rehearsal with a failing update of $fail)}"
  idle_check
  for s in "${PGM_SERVICES[@]}"; do running "$s" && before+=("$s"); done
  say "running before the run: ${before[*]}"

  # 1. Quiesce, in order.
  say "quiesce: pausing every torrent through the qBittorrent API"
  "${M[@]}" qbit stop-all
  sleep 5
  for s in pg-sonarr pg-radarr pg-bazarr; do
    say "quiesce: stopping $s"
    docker stop -t 30 "$s" >/dev/null
  done
  say "quiesce: stopping pg-qbittorrent"
  docker stop -t 30 pg-qbittorrent >/dev/null
  say "quiesce: stopping pg-gluetun"
  docker stop -t 30 pg-gluetun >/dev/null
  say "quiesce done; Jellyfin stays up"

  # 2. Snapshot what can be rolled back: configs and image digests.
  rm -rf "$SNAP"
  mkdir -p "$SNAP"
  for s in sonarr radarr bazarr prowlarr; do cp -a "$PGM_CFG/$s/config.xml" "$SNAP/$s.config.xml" 2>/dev/null || true; done
  cp -a "$PGM_CFG/bazarr/config/config.yaml" "$SNAP/bazarr.config.yaml"
  docker ps -a --format '{{.Names}} {{.Image}}' >"$SNAP/images.txt"
  say "snapshot: configs and image list saved"

  # 3. Update: pull the same pinned tags and recreate the containers.
  say "update: pulling the pinned images"
  "$S" pull
  if [[ -n $fail ]]; then
    # The new version of this service rewrites its config badly on first start.
    local cfg=$PGM_CFG/${fail#pg-}/config.xml
    printf '<Config>\n  <Port>broken-by-update</Port>\n  <ApiKey>' >"$cfg"
    chown "$PUID:$PGID" "$cfg"
    warn "update: $fail config rewritten by the new version"
  fi

  # 4. Bring back in dependency order, checking each step before the next.
  check_step "drives present and mounted" bash -c "mountpoint -q $PGM_MNT/tv && mountpoint -q $PGM_MNT/movies && mountpoint -q $PGM_MNT/downloads" || failed+=(drives)
  say "bring back: pg-gluetun"
  "$S" recreate pg-gluetun
  check_step "gluetun healthy" "$S" wait-healthy pg-gluetun 5 || failed+=(pg-gluetun)
  check_step "VPN leak check" "$S" leak-check || failed+=(leak-check)
  if [[ " ${before[*]} " == *" pg-qbittorrent "* ]]; then
    say "bring back: pg-qbittorrent"
    "$S" recreate pg-qbittorrent
    if check_step "qbittorrent answering" "${M[@]}" ready qbittorrent 10; then
      "${M[@]}" qbit start-all
      say "torrents resumed"
    else
      failed+=(pg-qbittorrent)
    fi
  fi
  for s in pg-prowlarr pg-sonarr pg-radarr pg-bazarr; do
    [[ " ${before[*]} " == *" $s "* ]] || continue
    say "bring back: $s"
    "$S" recreate "$s"
    check_step "$s answering" "${M[@]}" ready "${s#pg-}" 10 || failed+=("$s")
  done
  check_step "jellyfin streaming a test file" "${M[@]}" jf play "The Testcard Matter" 3 --direct || failed+=(pg-jellyfin)

  if [[ ${#failed[@]} -eq 0 ]]; then
    say "maintenance run finished: everything that was running is back"
  else
    alert "maintenance run finished with failures: ${failed[*]} did not come back; leaving them down for the rollback playbook"
  fi
}

rollback() {
  local s=$1
  say "rollback: restoring the pre-update config of $s"
  cp -a "$SNAP/${s#pg-}.config.xml" "$PGM_CFG/${s#pg-}/config.xml"
  "$S" recreate "$s"
  check_step "$s answering after rollback" "${M[@]}" ready "${s#pg-}" 10
  say "rollback of $s done"
}

case ${1:-} in
run) run "${2:-}" ;;
rollback) rollback "$2" ;;
*)
  sed -n '2,12p' "$0" >&2
  exit 2
  ;;
esac
