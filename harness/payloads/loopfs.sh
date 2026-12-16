#!/usr/bin/env bash
# A small ext4 file system on a loop file, mounted at /mnt/pg-NAME.
#
#   loopfs.sh create  NAME SIZE_MB
#   loopfs.sh destroy NAME
set -euo pipefail

cmd=${1:?usage: loopfs.sh create|destroy NAME [SIZE_MB]}
name=${2:?name}
dir=/var/tmp/pg-loop
img=$dir/$name.img
mnt=/mnt/pg-$name

case $cmd in
create)
  size=${3:?size in MB}
  mkdir -p "$dir" "$mnt"
  truncate -s "${size}M" "$img"
  mkfs.ext4 -q -F "$img"
  mount -o loop "$img" "$mnt"
  ;;
destroy)
  umount -f -l "$mnt" 2>/dev/null || true
  rm -f "$img"
  rmdir "$mnt" 2>/dev/null || true
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
