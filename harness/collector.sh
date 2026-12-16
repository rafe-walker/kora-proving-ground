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
# Assumed call shape (to be settled when the Tentacle exists):
#   "$PG_TENTACLE_BIN" --mode warn --out DIR/tentacle.jsonl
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
    spawn tentacle "$PG_TENTACLE_BIN" --mode warn --out "$dir/tentacle.jsonl"
  fi
  sleep 2
  ;;
stop)
  sleep 2 # let the last lines arrive
  for pidfile in "$state"/*.pid; do
    [[ -e $pidfile ]] || continue
    pid=$(cat "$pidfile")
    kill "$pid" 2>/dev/null || true
  done
  sleep 1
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
