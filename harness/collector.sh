#!/usr/bin/env bash
# Collector stub. Runs ON the target, as root.
#
#   collector.sh start DIR   begin collecting raw logs into DIR
#   collector.sh stop  DIR   stop and finish the files
#
# Writes: journal.jsonl, kmsg.txt, docker-events.jsonl (only where Docker runs),
# metrics.jsonl, and extra/*.
#
# Hook: when PG_TENTACLE_BIN is set, the real Tentacle runs as well, in warn
# mode, and its events and "would have done" plans go to DIR/tentacle.jsonl.
# The raw logs are still collected, so Kora can compare the two.
#   "$PG_TENTACLE_BIN" --mode warn --out DIR/tentacle.jsonl
# The call is the Tentacle's own Proving Ground hook (crates/tentacle/src/main.rs). It gets a
# config like a real device's (extra/tentacle.toml): device id "pg", the roles the scenario
# names (PG_TENTACLE_ROLES, for playbooks that match on device_role), and the Docker collector
# switched on wherever Docker runs on the target. A real device reaches Docker through a read-only
# events proxy; here the Tentacle runs as root and reads the socket directly. Defaults for the rest.
# SIGTERM ends it cleanly. What happened to it is written to DIR/extra/tentacle-status.json
# (docs/score-format.md), so a run where it could not start says so and is never silently
# scored as "missed". Its start line (extra/tentacle.err) names the collectors that really ran:
# the scorer compares them with the sources a fault writes to (outcome "blind").
set -euo pipefail

cmd=${1:?usage: collector.sh start|stop DIR}
dir=${2:?usage: collector.sh start|stop DIR}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
state=$dir/.collector
watched_files=(/var/log/dpkg.log /var/log/apt/term.log)
# More plain log files, kept as extra/<path under /var/log, slashes as dashes>
# (for example extra/nginx-error.log). Globs are expanded at start and stop.
watched_more=(/var/log/audit/audit.log /var/log/dnf5.log /var/log/dnf.log /var/log/dnf.rpm.log
  /var/log/pacman.log /var/log/messages /var/log/nginx/*.log
  /var/log/postgresql/*.log /var/log/redis/*.log /var/log/samba/log.smbd
  /var/log/unattended-upgrades/unattended-upgrades.log /var/log/pg-*.log)
more_name() { local n=${1#/var/log/}; echo "${n//\//-}"; }

# Write DIR/extra/tentacle-status.json from key=value pairs (values are text, true/false are booleans).
tentacle_status() {
  python3 - "$dir/extra/tentacle-status.json" "$@" <<'PY'
import json, os, sys
path, pairs = sys.argv[1], sys.argv[2:]
try:
    doc = json.load(open(path))
except (OSError, ValueError):
    doc = {}
for pair in pairs:
    key, _, val = pair.partition("=")
    doc[key] = {"true": True, "false": False}.get(val, val)
tmp = path + ".tmp"
json.dump(doc, open(tmp, "w"))
os.replace(tmp, path)
PY
}

# Write DIR/extra/tentacle.toml. Roles come from PG_TENTACLE_ROLES (comma separated, may be empty).
tentacle_config() {
  local roles="" r
  IFS=, read -r -a _roles <<<"${PG_TENTACLE_ROLES:-}"
  for r in ${_roles[@]+"${_roles[@]}"}; do
    [[ -z $r ]] || roles+="\"$r\", "
  done
  tentacle_docker=false
  if [[ -d $dir/.collector && -f $state/docker.pid ]]; then tentacle_docker=true; fi
  mkdir -p "$state/tentacle-state" "$state/tentacle-log"
  {
    echo 'device = "pg"'
    echo 'mode = "warn"'
    echo "roles = [${roles%, }]"
    echo "state_dir = \"$state/tentacle-state\""
    echo "log_dir = \"$state/tentacle-log\""
    # A real device has names to probe (empty would mean Kora's host name, and there is no Kora here):
    # without this the network collector runs no DNS probe at all.
    echo '[collectors.network]'
    echo 'dns_names = ["example.com"]'
    if [[ $tentacle_docker == true ]]; then
      echo '[collectors.docker]'
      echo 'enabled = true'
      echo 'socket = "/var/run/docker.sock"'
    fi
  } >"$dir/extra/tentacle.toml"
}

spawn() { # name command...
  local name=$1
  shift
  setsid nohup "$@" >>"$dir/extra/$name.out" 2>>"$dir/extra/$name.err" </dev/null &
  echo $! >"$state/$name.pid"
}

case $cmd in
start)
  mkdir -p "$dir/extra" "$state"
  for f in "${watched_files[@]}"; do
    base=$(basename "$f")
    n=0
    [[ ! -f $f ]] || n=$(wc -l <"$f")
    echo "$n" >"$state/$base.lines"
  done
  for f in "${watched_more[@]}"; do
    [[ -f $f ]] || continue
    name=$(more_name "$f")
    wc -l <"$f" >"$state/more-$name.lines"
  done
  # The collectors write straight to their own files, so stdout is the file.
  setsid nohup journalctl --follow --lines=0 --output=json --no-pager \
    >"$dir/journal.jsonl" 2>"$dir/extra/journalctl.err" </dev/null &
  echo $! >"$state/journal.pid"
  setsid nohup dmesg --follow-new --time-format iso \
    >"$dir/kmsg.txt" 2>"$dir/extra/dmesg.err" </dev/null &
  echo $! >"$state/kmsg.pid"
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    setsid nohup docker events --format '{{json .}}' \
      >"$dir/docker-events.jsonl" 2>"$dir/extra/docker-events.err" </dev/null &
    echo $! >"$state/docker.pid"
  fi
  setsid nohup python3 "$here/metrics.py" "$dir/metrics.jsonl" \
    >/dev/null 2>"$dir/extra/metrics.err" </dev/null &
  echo $! >"$state/metrics.pid"
  if [[ -n ${PG_TENTACLE_BIN:-} ]]; then
    # Does the binary run here at all (glibc, architecture)? Say so either way.
    if tver=$("$PG_TENTACLE_BIN" --version 2>&1); then
      tentacle_config
      if ! tcheck=$("$PG_TENTACLE_BIN" check-config --config "$dir/extra/tentacle.toml" 2>&1); then
        tentacle_status state=cannot_run "error=config refused: $(printf '%s' "$tcheck" | head -n 1 | cut -c1-160)" "arch=$(uname -m)"
        sleep 2
        exit 0
      fi
      spawn tentacle "$PG_TENTACLE_BIN" --config "$dir/extra/tentacle.toml" --mode warn --out "$dir/tentacle.jsonl"
      tentacle_status state=started "version=$tver" "pid=$(cat "$state/tentacle.pid")" "arch=$(uname -m)" "docker=$tentacle_docker"
    else
      tentacle_status state=cannot_run "error=$(printf '%s' "$tver" | head -n 1 | cut -c1-200)" "arch=$(uname -m)"
    fi
  fi
  sleep 2
  ;;
stop)
  sleep 2 # let the last lines arrive
  tpid=""
  if [[ -f $state/tentacle.pid ]]; then
    tpid=$(cat "$state/tentacle.pid")
    if kill -0 "$tpid" 2>/dev/null; then tentacle_status alive_at_stop=true; else tentacle_status alive_at_stop=false; fi
  fi
  for pidfile in "$state"/*.pid; do
    [[ -e $pidfile ]] || continue
    pid=$(cat "$pidfile")
    kill "$pid" 2>/dev/null || true
  done
  sleep 1
  # SIGTERM makes the Tentacle flush what it holds and write it before it exits: wait for that.
  if [[ -n $tpid ]]; then
    for _ in $(seq 1 24); do
      kill -0 "$tpid" 2>/dev/null || break
      sleep 0.5
    done
    if kill -0 "$tpid" 2>/dev/null; then
      kill -9 "$tpid" 2>/dev/null || true
      tentacle_status exited_cleanly=false
    else
      tentacle_status exited_cleanly=true
    fi
  fi
  for f in "${watched_files[@]}"; do
    base=$(basename "$f")
    if [[ -f $f && -f $state/$base.lines ]]; then
      tail -n +"$(($(cat "$state/$base.lines") + 1))" "$f" >"$dir/extra/$base" || true
    fi
  done
  for f in "${watched_more[@]}"; do
    [[ -f $f ]] || continue
    name=$(more_name "$f")
    n=0
    [[ ! -f $state/more-$name.lines ]] || n=$(cat "$state/more-$name.lines")
    # A file that shrank was rotated: keep all of it.
    [[ $(wc -l <"$f") -ge $n ]] || n=0
    tail -n +"$((n + 1))" "$f" >"$dir/extra/$name" || true
    [[ -s $dir/extra/$name ]] || rm -f "$dir/extra/$name"
  done
  # The docker file only exists where Docker runs; drop it if it stayed empty.
  [[ -s $dir/docker-events.jsonl ]] || rm -f "$dir/docker-events.jsonl"
  { uname -srm; grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release; } >"$dir/extra/system.txt" || true
  rm -rf "$state"
  ;;
*)
  echo "usage: collector.sh start|stop DIR" >&2
  exit 2
  ;;
esac
