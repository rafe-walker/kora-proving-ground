#!/usr/bin/env bash
# Background helpers for service scenarios: start a command detached with a
# pid file, stop it again (repairs always call stop; a missing one is fine).
#
#   bg.sh start NAME COMMAND [ARGS...]
#   bg.sh stop  NAME
set -euo pipefail

cmd=${1:?usage: bg.sh start|stop NAME [COMMAND...]}
name=${2:?name}
pidfile=/run/pg-bg-$name.pid

case $cmd in
start)
  shift 2
  setsid nohup "$@" >/dev/null 2>&1 </dev/null &
  echo $! >"$pidfile"
  ;;
stop)
  if [[ -f $pidfile ]]; then
    pid=$(cat "$pidfile")
    # setsid made the child a session leader: stop the whole group.
    kill -- -"$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
    rm -f "$pidfile"
  fi
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
