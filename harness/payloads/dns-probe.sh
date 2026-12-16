#!/usr/bin/env bash
# Look up a name once a second for N seconds and log what the resolver said,
# the way a client with a broken resolver would.
#
#   dns-probe.sh SECONDS
set -euo pipefail

secs=${1:?usage: dns-probe.sh SECONDS}
for _ in $(seq 1 "$secs"); do
  if timeout 4 getent hosts probe.example.net >/dev/null; then
    echo "pg-dns-probe: lookup of probe.example.net ok"
  else
    echo "pg-dns-probe: lookup of probe.example.net failed: Temporary failure in name resolution"
  fi
  sleep 1
done 2>&1 | systemd-cat -t pg-dns-probe
