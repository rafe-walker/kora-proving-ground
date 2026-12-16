#!/usr/bin/env bash
# scsi_debug variants for the hardware scenarios. Real kernel, fake disks.
#
#   scsidbg.sh medium-up | medium-read      a disk with a bad LBA range; read it
#   scsidbg.sh timeout-up | timeout-storm   a disk whose commands time out (reset storm)
#   scsidbg.sh rename-up | rename-go        three disks; the middle one is held open,
#                                           removed, and a new one appears under a new name
#   scsidbg.sh usb-up | usb-loop            a disk that disconnects and reconnects
#   scsidbg.sh down                         clean everything up
set -euo pipefail

state=/var/tmp/pg-scsidbg
drv=/sys/bus/pseudo/drivers/scsi_debug
mkdir -p "$state"

wait_disks() { # wanted count
  local i
  for i in $(seq 1 40); do
    [[ $(list_disks | wc -l) -ge $1 ]] && return 0
    sleep 0.5
  done
  echo "scsi_debug disks did not appear" >&2
  return 1
}
list_disks() {
  local b
  for b in "$drv"/adapter*/host*/target*/*/block/*; do
    [[ -e $b ]] && basename "$b"
  done | sort
}
kmsg() { printf '%s\n' "$1" >/dev/kmsg; }

case ${1:?usage: scsidbg.sh CMD} in
medium-up)
  modprobe scsi_debug dev_size_mb=64 add_host=1 opts=2
  wait_disks 1
  list_disks | head -1 >"$state/dev"
  ;;
medium-read)
  dev=$(cat "$state/dev")
  # opts=2 makes LBA 0x1234 (4660) and the next few unreadable.
  for i in 1 2 3 4; do
    dd if="/dev/$dev" of=/dev/null bs=512 skip=4660 count=8 iflag=direct 2>&1 | systemd-cat -t pg-reader || true
    sleep 1
  done
  ;;
timeout-up)
  modprobe scsi_debug dev_size_mb=64 add_host=1 statistics=1
  wait_disks 1
  dev=$(list_disks | head -1)
  echo "$dev" >"$state/dev"
  echo 63 >/proc/sys/dev/scsi/logging_level # ERROR=7, TIMEOUT=7: make the SCSI error handler talk
  echo 5 >"/sys/block/$dev/device/timeout"
  echo 4 >"/sys/block/$dev/device/eh_timeout" 2>/dev/null || true
  ;;
timeout-storm)
  dev=$(cat "$state/dev")
  echo 4 >"$drv/opts"      # SDEBUG_OPT_TIMEOUT: swallow commands
  echo 2 >"$drv/every_nth" # every second command
  for i in 1 2 3 4 5 6; do
    timeout 60 dd if="/dev/$dev" of=/dev/null bs=4096 skip=$((i * 16)) count=4 iflag=direct 2>&1 | systemd-cat -t pg-reader || true
  done
  echo 0 >"$drv/opts"
  echo 0 >"$drv/every_nth"
  ;;
rename-up)
  modprobe scsi_debug dev_size_mb=64 add_host=3
  wait_disks 3
  list_disks >"$state/disks"
  # the middle disk is the one that will be renamed
  sed -n 2p "$state/disks" >"$state/dev"
  mkfs.ext4 -q -F "/dev/$(cat "$state/dev")"
  mkdir -p /mnt/pg-rename
  mount "/dev/$(cat "$state/dev")" /mnt/pg-rename
  ;;
rename-go)
  dev=$(cat "$state/dev")
  # A process keeps the old name busy, as a mount or a service would.
  setsid -f sleep 600 <"/dev/$dev" >/dev/null 2>&1 || true
  echo 1 >"/sys/block/$dev/device/delete"
  sleep 2
  echo 1 >"$drv/add_host"
  sleep 3
  list_disks | tr '\n' ' ' | systemd-cat -t pg-disks
  ;;
usb-up)
  modprobe scsi_debug dev_size_mb=32 add_host=1
  wait_disks 1
  ;;
usb-loop)
  for i in 1 2 3 4 5; do
    dev=$(list_disks | head -1)
    kmsg "<6>usb 2-1: USB disconnect, device number $((i + 2))"
    [[ -z $dev ]] || echo 1 >"/sys/block/$dev/device/delete"
    sleep 1.5
    kmsg "<6>usb 2-1: new SuperSpeed USB device number $((i + 3)) using xhci_hcd"
    kmsg "<6>usb 2-1: New USB device found, idVendor=0000, idProduct=0001, bcdDevice= 1.00"
    kmsg "<6>usb-storage 2-1:1.0: USB Mass Storage device detected"
    echo 1 >"$drv/add_host"
    sleep 2
  done
  ;;
down)
  echo 0 >/proc/sys/dev/scsi/logging_level 2>/dev/null || true
  umount -f -l /mnt/pg-rename 2>/dev/null || true
  pkill -f 'sleep 600' 2>/dev/null || true
  echo 0 >"$drv/opts" 2>/dev/null || true
  echo 0 >"$drv/every_nth" 2>/dev/null || true
  for d in $(list_disks); do echo 1 >"/sys/block/$d/device/delete" 2>/dev/null || true; done
  sleep 1
  modprobe -r scsi_debug 2>/dev/null || true
  rmdir /mnt/pg-rename 2>/dev/null || true
  rm -rf "$state"
  ;;
*)
  echo "unknown command" >&2
  exit 2
  ;;
esac
