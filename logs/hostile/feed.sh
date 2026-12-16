#!/usr/bin/env bash
# Feed one kind of hostile input into the journal, three times with a pause,
# as an unprivileged-looking program called pg-hostile would.
#
#   feed.sh KIND   (see gen.py for the kinds)
set -euo pipefail

kind=${1:?usage: feed.sh KIND}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

for _ in 1 2 3; do
  python3 "$here/gen.py" "$kind" | systemd-cat -t pg-hostile
  sleep 2
done
