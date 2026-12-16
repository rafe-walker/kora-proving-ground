#!/bin/sh
# Collector for the haos target. Home Assistant OS has no real bash and no
# python, so this is the same job as collector.sh in plain POSIX sh: it writes
# journal.jsonl, kmsg.txt (the kernel's lines from the journal), docker-events.jsonl,
# a small metrics.jsonl (load average only), and extra/. The target copies it
# over /mnt/data/pg/harness/collector.sh after the harness is unpacked.
#
#   collector.sh start DIR | stop DIR
cmd=${1:?usage: collector.sh start|stop DIR}
dir=${2:?usage: collector.sh start|stop DIR}
state=$dir/.collector

# spawn NAME OUTFILE COMMAND...  (the child writes its own pid, then becomes the command)
spawn() {
  name=$1
  out=$2
  shift 2
  nohup sh -c 'echo $$ >"$0"; exec "$@"' "$state/$name.pid" "$@" >"$out" 2>"$dir/extra/$name.err" </dev/null &
}

case $cmd in
start)
  mkdir -p "$dir/extra" "$state"
  spawn journal "$dir/journal.jsonl" journalctl --follow --lines=0 --output=json --no-pager
  spawn kmsg "$dir/kmsg.txt" journalctl --dmesg --follow --lines=0 --output=short-iso --no-pager
  if docker info >/dev/null 2>&1; then
    spawn docker "$dir/docker-events.jsonl" docker events --format '{{json .}}'
  fi
  spawn metrics "$dir/metrics.jsonl" sh -c 'while :; do printf "{\"ts\":\"%s\",\"loadavg\":[%s]}\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(cut -d" " -f1-3 /proc/loadavg | tr " " ,)"; sleep 5; done'
  sleep 2
  ;;
stop)
  sleep 2
  for f in "$state"/*.pid; do
    [ -e "$f" ] || continue
    kill "$(cat "$f")" 2>/dev/null
  done
  sleep 1
  [ -s "$dir/docker-events.jsonl" ] || rm -f "$dir/docker-events.jsonl"
  {
    uname -srm
    grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release
  } >"$dir/extra/system.txt"
  rm -rf "$state"
  ;;
*)
  echo "usage: collector.sh start|stop DIR" >&2
  exit 2
  ;;
esac
exit 0
