#!/usr/bin/env bash
# Wait for a background replay (replay.py --bg PIDFILE) to finish.
# Exits 0 when it is done, 1 when it is still running after the wait.
#
#   wait-replay.sh PIDFILE [SECONDS]
set -euo pipefail

pidfile=${1:?usage: wait-replay.sh PIDFILE [SECONDS]}
secs=${2:-270}
pid=$(cat "$pidfile")
for ((i = 0; i < secs; i += 3)); do
  kill -0 "$pid" 2>/dev/null || exit 0
  sleep 3
done
exit 1
