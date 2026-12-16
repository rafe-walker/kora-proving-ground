#!/usr/bin/env bash
# Fail unless a line shows up where Kora would read it. A scenario that
# cannot show its own fault in the logs is a broken scenario.
#
#   expect.sh kernel|journal TEXT [SECONDS]      TEXT is a fixed string
set -euo pipefail

src=${1:?usage: expect.sh kernel|journal TEXT [SECONDS]}
text=${2:?text}
secs=${3:-30}
out=$(mktemp)
trap 'rm -f "$out"' EXIT

for ((i = 0; i <= secs; i += 2)); do
  case $src in
  kernel) dmesg >"$out" 2>/dev/null || true ;;
  journal) journalctl --no-pager -o cat --since '-45min' >"$out" 2>/dev/null || true ;;
  *)
    echo "unknown source $src" >&2
    exit 2
    ;;
  esac
  if grep -qF -- "$text" "$out"; then
    grep -F -m1 -- "$text" "$out" | cut -c1-200 >&2
    exit 0
  fi
  sleep 2
done
echo "expected line never appeared in the $src log: $text" >&2
exit 1
