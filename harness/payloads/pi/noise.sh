#!/usr/bin/env bash
# Real background noise, so a replayed fault does not sit alone in a quiet log.
# Systemd starts and stops short units, the kernel logs a cache drop now and
# then, and a little real disk and CPU work runs underneath.
#
#   noise.sh start | stop
set -euo pipefail

state=/var/tmp/pg-pi-noise
cmd=${1:?usage: noise.sh start|stop}

case $cmd in
start)
  mkdir -p "$state"
  setsid nohup bash -c '
    i=0
    while :; do
      i=$((i + 1))
      systemd-run --quiet --collect --unit="pg-noise-$((i % 500))" /bin/true >/dev/null 2>&1 || true
      if [ $((i % 8)) -eq 0 ]; then sysctl -q vm.drop_caches=3 || true; fi
      if [ $((i % 5)) -eq 0 ]; then dd if=/dev/zero of=/var/tmp/pg-noise.dat bs=1M count=8 conv=fsync 2>/dev/null || true; rm -f /var/tmp/pg-noise.dat; fi
      sleep 3
    done' >/dev/null 2>&1 </dev/null &
  echo $! >"$state/noise.pid"
  if command -v stress-ng >/dev/null 2>&1; then
    setsid nohup stress-ng --cpu 1 --cpu-load 8 --timeout 3000s >/dev/null 2>&1 </dev/null &
    echo $! >"$state/stress.pid"
  fi
  ;;
stop)
  for f in "$state"/*.pid; do
    [[ -e $f ]] || continue
    kill "$(cat "$f")" 2>/dev/null || true
  done
  pkill -f 'stress-ng --cpu 1 --cpu-load 8' 2>/dev/null || true
  rm -rf "$state" /var/tmp/pg-noise.dat
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
