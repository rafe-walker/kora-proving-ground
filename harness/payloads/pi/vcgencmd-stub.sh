#!/usr/bin/env bash
# Put a stand-in for the Raspberry Pi tool vcgencmd on the target. It answers
# in the real output formats from state files that replay.py updates, so a
# probe that runs "vcgencmd get_throttled" sees what a Pi would say.
#
#   vcgencmd-stub.sh install | remove
set -euo pipefail

cmd=${1:?usage: vcgencmd-stub.sh install|remove}
case $cmd in
install)
  mkdir -p /var/tmp/pg-vcgencmd
  cat >/usr/local/bin/vcgencmd <<'STUB'
#!/bin/sh
d=/var/tmp/pg-vcgencmd
get() { if [ -s "$d/$1" ]; then cat "$d/$1"; else echo "$2"; fi; }
case "$1 $2" in
"get_throttled "*) echo "throttled=$(get throttled 0x0)" ;;
"measure_temp "*) echo "temp=$(get temp 45.1)'C" ;;
"measure_clock arm") echo "frequency(48)=$(get arm_clock 1500398464)" ;;
"measure_volts "*) echo "volt=$(get volt 0.8338)V" ;;
*) echo "error=1 error_msg=\"Command not registered\""; exit 1 ;;
esac
STUB
  chmod +x /usr/local/bin/vcgencmd
  ;;
remove)
  rm -f /usr/local/bin/vcgencmd
  rm -rf /var/tmp/pg-vcgencmd
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
