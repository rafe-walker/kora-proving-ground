#!/usr/bin/env bash
# Write recorded kernel-style lines into /dev/kmsg, so the target logs them as
# if the kernel had printed them. Each input line is "<level>message".
#
#   kmsg-replay.sh FILE [DELAY_SECONDS]
set -euo pipefail

file=${1:?usage: kmsg-replay.sh FILE [DELAY_SECONDS]}
delay=${2:-0.5}

while IFS= read -r line; do
  [[ -n $line && $line != '#'* ]] || continue
  printf '%s\n' "$line" >/dev/kmsg
  sleep "$delay"
done <"$file"
