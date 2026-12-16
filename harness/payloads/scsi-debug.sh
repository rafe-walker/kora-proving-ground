#!/usr/bin/env bash
# A fake SCSI disk from the kernel's scsi_debug module, with an ext4 file
# system on it mounted at /mnt/pg-scsi.
#
#   scsi-debug.sh create     load the module, format, mount
#   scsi-debug.sh drop       delete the device while it is mounted (a drive that vanishes)
#   scsi-debug.sh destroy    clean up and unload
set -euo pipefail

cmd=${1:?usage: scsi-debug.sh create|drop|destroy}
mnt=/mnt/pg-scsi
state=/var/tmp/pg-scsi-dev

find_dev() {
  local b
  for b in /sys/bus/pseudo/drivers/scsi_debug/adapter*/host*/target*/*/block/*; do
    [[ -e $b ]] && basename "$b" && return 0
  done
  return 1
}

case $cmd in
create)
  modprobe scsi_debug dev_size_mb=64 add_host=1
  dev=""
  for _ in $(seq 1 20); do
    dev=$(find_dev || true)
    [[ -z $dev ]] || break
    sleep 0.5
  done
  [[ -n $dev ]] || {
    echo "scsi_debug disk did not appear" >&2
    exit 1
  }
  echo "$dev" >"$state"
  mkdir -p "$mnt"
  mkfs.ext4 -q -F "/dev/$dev"
  mount "/dev/$dev" "$mnt"
  ;;
drop)
  dev=$(cat "$state")
  echo 1 >"/sys/block/$dev/device/delete"
  ;;
destroy)
  umount -f -l "$mnt" 2>/dev/null || true
  modprobe -r scsi_debug 2>/dev/null || true
  rmdir "$mnt" 2>/dev/null || true
  rm -f "$state"
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
