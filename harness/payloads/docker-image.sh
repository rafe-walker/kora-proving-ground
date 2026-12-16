#!/usr/bin/env bash
# Pull a tiny image (a mirror first, to stay clear of pull limits) and print its name.
set -euo pipefail

for ref in public.ecr.aws/docker/library/busybox:1.37 busybox:1.37; do
  if docker pull -q "$ref" >/dev/null 2>&1; then
    echo "$ref" | tee /var/tmp/pg-docker-image
    exit 0
  fi
done
echo "could not pull a busybox image" >&2
exit 1
