#!/usr/bin/env bash
# Device-mapper helper: an ext4 file system on a loop file behind a dm device,
# so the table can be swapped for dm-flakey or dm-error underneath it.
#
#   dm.sh create  NAME SIZE_MB        make, format and mount /mnt/pg-NAME
#   dm.sh flakey  NAME UP_S DOWN_S    swap in dm-flakey (errors while "down")
#   dm.sh error   NAME                swap in dm-error (every I/O fails)
#   dm.sh linear  NAME                put the healthy table back
#   dm.sh destroy NAME                unmount and remove everything
set -euo pipefail

cmd=${1:?usage: dm.sh create|flakey|error|linear|destroy NAME ...}
name=${2:?name}
dir=/var/tmp/pg-dm
img=$dir/$name.img
mnt=/mnt/pg-$name
dm=pg-$name

loopdev() { losetup --associated "$img" | head -n1 | cut -d: -f1; }
sectors() { blockdev --getsz "/dev/mapper/$dm"; }

reload() { # table
  dmsetup suspend --noflush "$dm" 2>/dev/null || true
  dmsetup load "$dm" --table "$1"
  dmsetup resume "$dm"
}

case $cmd in
create)
  size=${3:?size in MB}
  modprobe dm_flakey 2>/dev/null || true
  modprobe dm_mod 2>/dev/null || true
  mkdir -p "$dir" "$mnt"
  truncate -s "${size}M" "$img"
  loop=$(losetup --find --show "$img")
  dmsetup create "$dm" --table "0 $((size * 2048)) linear $loop 0"
  mkfs.ext4 -q -F "/dev/mapper/$dm"
  mount -o errors=remount-ro "/dev/mapper/$dm" "$mnt"
  ;;
flakey)
  up=${3:?up seconds}
  down=${4:?down seconds}
  reload "0 $(sectors) flakey $(loopdev) 0 $up $down"
  ;;
error)
  reload "0 $(sectors) error"
  ;;
linear)
  reload "0 $(sectors) linear $(loopdev) 0"
  ;;
destroy)
  loop=$(loopdev || true)
  umount -f -l "$mnt" 2>/dev/null || true
  dmsetup remove --force "$dm" 2>/dev/null || true
  [[ -z $loop ]] || losetup -d "$loop" 2>/dev/null || true
  rm -f "$img"
  rmdir "$mnt" 2>/dev/null || true
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
