#!/usr/bin/env bash
# Target: a real Home Assistant OS virtual machine (the "ova" image) under KVM.
# The host shell is reached over ssh on port 22222, with a key handed to the
# OS on a small USB disk labelled CONFIG, which is how HAOS takes ssh keys.
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info.
#
# First boot is slow: the Supervisor pulls the Core container and the plug-in
# containers from the internet. t_up waits for that; the scenario's time limit
# starts afterwards.

# shellcheck source=target-vm.sh
source "$PG_HARNESS/target-vm.sh" # for vm_enable_kvm and the work directory
PG_HAOS_VERSION=${PG_HAOS_VERSION:-18.4}
# SHA-256 of haos_ova-<version>.qcow2.xz, from the release asset digest
# (gh api repos/home-assistant/operating-system/releases/tags/<version>).
# A different PG_HAOS_VERSION needs its own PG_HAOS_SHA256.
if [[ $PG_HAOS_VERSION == 18.4 ]]; then
  PG_HAOS_SHA256=${PG_HAOS_SHA256:-756ec485b1b153099ca53e88a5eebd63a801d56b791afe5c6d63ef94a35dc02d}
fi
PG_HAOS_PORT=${PG_HAOS_PORT:-2223}
# HAOS has a read-only root; /mnt/data is the writable data partition.
export PG_REMOTE_HOME=/mnt/data/pg
export PG_REMOTE_OUT=/mnt/data/pg-bundle

haos_opts=(-i "$PG_VM_WORK/id_ed25519" -p "$PG_HAOS_PORT"
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ServerAliveInterval=15 -o ConnectTimeout=10 -o BatchMode=yes)
haos_ssh() { ssh "${haos_opts[@]}" root@127.0.0.1 "$@"; }

t_up() {
  log "target: Home Assistant OS $PG_HAOS_VERSION under KVM"
  export DEBIAN_FRONTEND=noninteractive
  vm_enable_kvm
  sudo apt-get update -qq
  sudo apt-get install -y -qq qemu-system-x86 qemu-utils ovmf xz-utils e2fsprogs openssh-client >/dev/null
  mkdir -p "$PG_VM_WORK"
  cd "$PG_VM_WORK" || die "cannot enter $PG_VM_WORK"

  local base=https://github.com/home-assistant/operating-system/releases/download/$PG_HAOS_VERSION
  local name=haos_ova-$PG_HAOS_VERSION.qcow2
  log "downloading $name.xz"
  curl -fsSL --retry 5 --retry-delay 3 -o "$name.xz" "$base/$name.xz"
  [[ -n ${PG_HAOS_SHA256:-} ]] || die "PG_HAOS_VERSION=$PG_HAOS_VERSION needs a matching PG_HAOS_SHA256"
  echo "$PG_HAOS_SHA256  $name.xz" | sha256sum -c - >&2 || die "the HAOS image checksum does not match"
  xz -d -f "$name.xz"
  mv "$name" haos.qcow2

  ssh-keygen -q -t ed25519 -N '' -C pg-run -f id_ed25519
  mkdir -p cfgdir
  cp id_ed25519.pub cfgdir/authorized_keys
  truncate -s 16M cfg.img
  mkfs.ext4 -q -L CONFIG -d cfgdir cfg.img

  cp /usr/share/OVMF/OVMF_VARS_4M.fd vars.fd
  log "booting Home Assistant OS"
  qemu-system-x86_64 -enable-kvm -cpu host -machine q35 -smp 2 -m 4096 -rtc base=utc \
    -display none -serial "file:$PG_VM_WORK/console.log" \
    -daemonize -pidfile "$PG_VM_WORK/qemu.pid" \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file=vars.fd \
    -drive file=haos.qcow2,if=virtio,format=qcow2 \
    -device qemu-xhci,id=xhci -drive file=cfg.img,if=none,id=cfg,format=raw \
    -device usb-storage,bus=xhci.0,drive=cfg \
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$PG_HAOS_PORT-:22222" \
    -device virtio-net-pci,netdev=n0

  local i
  for i in $(seq 1 150); do
    haos_ssh true 2>/dev/null && break
    sleep 6
    [[ $i -lt 150 ]] || {
      tail -n 40 "$PG_VM_WORK/console.log" >&2 || true
      die "Home Assistant OS never accepted ssh on port 22222"
    }
  done
  # Not pinned: once the OS is up, its Supervisor pulls its own containers
  # (Supervisor, Core, DNS, CLI and more) from the internet at their latest versions.
  log "the OS is up; waiting for the Supervisor to install and start Home Assistant Core"
  # Core first runs as a "landing page" image; the real one comes once the Supervisor has pulled it.
  for i in $(seq 1 200); do
    if haos_ssh "docker ps --format '{{.Names}} {{.Image}} {{.Status}}'" 2>/dev/null | grep '^homeassistant ' | grep -v landingpage | grep -q ' Up '; then break; fi
    sleep 6
    [[ $i -lt 200 ]] || {
      haos_ssh 'docker ps -a; docker logs --tail 40 hassio_supervisor' >&2 2>&1 || true
      die "Home Assistant Core never started under the Supervisor"
    }
  done
  haos_ssh "docker ps --format '{{.Names}} {{.Image}} {{.Status}}'" >&2 || true
  log "copying the harness in"
  haos_ssh 'mkdir -p /mnt/data/pg /mnt/data/pg-bundle'
  tar -C "$PG_ROOT" --exclude=./vm-work --exclude=./bundle --exclude=./.git -cf - . | haos_ssh 'tar -C /mnt/data/pg -xf -'
  # The OS has no real bash and no python: its own collector replaces the stock one.
  haos_ssh 'cat > /mnt/data/pg/harness/collector.sh && chmod +x /mnt/data/pg/harness/collector.sh' <"$PG_HARNESS/haos-collector.sh"
  cd "$PG_ROOT" || die "cannot return to $PG_ROOT"
}

# Run a shell snippet as root on the OS host, with a time cap. HAOS has no sudo.
t_run() {
  local cap=${PG_STEP_CAP:-300}
  printf '%s\n' "$1" | haos_ssh 'cat > /mnt/data/pg-step.sh'
  haos_ssh "timeout $cap bash -eu -o pipefail /mnt/data/pg-step.sh </dev/null" </dev/null
}

t_fetch() { # remote dir -> local dir
  haos_ssh "tar -C $1 -cf - ." | tar -C "$2" -xf -
  cp "$PG_VM_WORK/console.log" "$2/extra/vm-console.log" 2>/dev/null || true
}

t_down() {
  if [[ -f $PG_VM_WORK/qemu.pid ]]; then
    kill "$(cat "$PG_VM_WORK/qemu.pid")" 2>/dev/null || true
  fi
}

t_info() {
  printf '{"kind":"haos","image":"haos_ova-%s","kernel":"%s"}' "$PG_HAOS_VERSION" "$(haos_ssh 'uname -r' 2>/dev/null || true)"
}
