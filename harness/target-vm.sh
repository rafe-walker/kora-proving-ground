#!/usr/bin/env bash
# Target: a full KVM virtual machine (Ubuntu 24.04 cloud image under qemu).
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info.

PG_VM_WORK=${PG_VM_WORK:-$PG_ROOT/vm-work}
PG_VM_PORT=${PG_VM_PORT:-2222}
PG_VM_IMAGE_URL=${PG_VM_IMAGE_URL:-https://cloud-images.ubuntu.com/noble/current}
PG_VM_IMAGE_NAME=noble-server-cloudimg-amd64.img
PG_VM_USER=pg

vm_ssh_opts=(-i "$PG_VM_WORK/id_ed25519" -p "$PG_VM_PORT"
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ServerAliveInterval=15 -o ConnectTimeout=10 -o BatchMode=yes)

vm_ssh() { ssh "${vm_ssh_opts[@]}" "$PG_VM_USER@127.0.0.1" "$@"; }

vm_enable_kvm() {
  # The usual udev rule that makes /dev/kvm usable by the runner user.
  echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' |
    sudo tee /etc/udev/rules.d/99-kvm4all.rules >/dev/null
  sudo udevadm control --reload-rules
  sudo udevadm trigger --name-match=kvm
  sudo udevadm settle || true
  local i
  for i in $(seq 1 10); do
    [[ -w /dev/kvm ]] && return 0
    sleep 1
  done
  ls -l /dev/kvm >&2 || true
  id >&2
  [[ -e /dev/kvm ]] || die "no /dev/kvm on this runner: the vm target cannot run here"
  die "/dev/kvm is not writable after the udev rule"
}

t_up() {
  log "target: KVM virtual machine (Ubuntu 24.04 cloud image)"
  export DEBIAN_FRONTEND=noninteractive
  vm_enable_kvm
  sudo apt-get update -qq
  sudo apt-get install -y -qq qemu-system-x86 qemu-utils cloud-image-utils openssh-client >/dev/null
  mkdir -p "$PG_VM_WORK"
  cd "$PG_VM_WORK" || die "cannot enter $PG_VM_WORK"

  log "downloading the cloud image"
  curl -fsSL --retry 5 --retry-delay 3 -o base.img "$PG_VM_IMAGE_URL/$PG_VM_IMAGE_NAME"
  curl -fsSL --retry 5 -o SHA256SUMS "$PG_VM_IMAGE_URL/SHA256SUMS"
  local want got
  want=$(awk -v n="*$PG_VM_IMAGE_NAME" '$2==n {print $1}' SHA256SUMS)
  got=$(sha256sum base.img | awk '{print $1}')
  [[ -n $want && $want == "$got" ]] || die "cloud image checksum mismatch"
  PG_VM_IMAGE_SHA=$got

  qemu-img create -q -f qcow2 -F qcow2 -b base.img vm.qcow2 12G
  ssh-keygen -q -t ed25519 -N '' -C pg-run -f id_ed25519
  local pub
  pub=$(cat id_ed25519.pub)
  cat >user-data <<UD
#cloud-config
hostname: pg-vm
ssh_pwauth: false
users:
  - name: $PG_VM_USER
    shell: /bin/bash
    sudo: ALL=(ALL) NOPASSWD:ALL
    ssh_authorized_keys:
      - $pub
package_update: true
packages: [stress-ng, sshpass, jq, python3, e2fsprogs, dmsetup, kmod]
UD
  printf 'instance-id: pg-%s\nlocal-hostname: pg-vm\n' "$(date -u +%s)" >meta-data
  cloud-localds seed.img user-data meta-data

  log "booting the VM"
  qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 4096 -rtc base=utc \
    -display none -serial "file:$PG_VM_WORK/console.log" \
    -daemonize -pidfile "$PG_VM_WORK/qemu.pid" \
    -drive "file=vm.qcow2,if=virtio,format=qcow2" \
    -drive "file=seed.img,if=virtio,format=raw" \
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$PG_VM_PORT-:22" \
    -device virtio-net-pci,netdev=n0

  local i
  for i in $(seq 1 90); do
    vm_ssh true 2>/dev/null && break
    sleep 4
    [[ $i -lt 90 ]] || die "VM never accepted ssh"
  done
  log "VM is up; waiting for cloud-init"
  vm_ssh 'sudo cloud-init status --wait' >/dev/null || log "cloud-init reported a problem"

  # The kernel modules the disk scenarios need; the cloud kernel may keep them in -extra.
  vm_ssh 'sudo modprobe -n scsi_debug && sudo modprobe -n dm_flakey' >/dev/null 2>&1 ||
    vm_ssh 'sudo apt-get install -y -qq "linux-modules-extra-$(uname -r)"' >/dev/null || true

  vm_ssh 'sudo mkdir -p /opt/pg /var/tmp/pg-bundle && sudo chown -R pg /opt/pg'
  tar -C "$PG_ROOT" --exclude=./vm-work --exclude=./bundle --exclude=./.git -cf - . |
    vm_ssh 'tar -C /opt/pg -xf -'
  if [[ -n ${PG_TENTACLE_BIN:-} && -f $PG_TENTACLE_BIN ]]; then
    vm_ssh 'cat > /opt/pg/tentacle && chmod +x /opt/pg/tentacle' <"$PG_TENTACLE_BIN"
    PG_TENTACLE_BIN=/opt/pg/tentacle
    export PG_TENTACLE_BIN
  fi
  cd "$PG_ROOT" || die "cannot return to $PG_ROOT"
}

# Run a shell snippet as root inside the VM, with a time cap.
t_run() {
  local cap=${PG_STEP_CAP:-300}
  printf '%s\n' "$1" | vm_ssh 'cat > /tmp/pg-step.sh'
  vm_ssh "sudo timeout $cap env DEBIAN_FRONTEND=noninteractive bash -euo pipefail /tmp/pg-step.sh </dev/null"
}

t_fetch() { # remote dir -> local dir
  vm_ssh "sudo chown -R pg $1 && tar -C $1 -cf - ." | tar -C "$2" -xf -
  cp "$PG_VM_WORK/console.log" "$2/extra/vm-console.log" 2>/dev/null || true
}

t_down() {
  if [[ -f $PG_VM_WORK/qemu.pid ]]; then
    kill "$(cat "$PG_VM_WORK/qemu.pid")" 2>/dev/null || true
  fi
}

t_info() {
  printf '{"kind":"vm","image":"ubuntu-24.04-cloudimg-amd64","image_sha256":"%s","kernel":"%s"}' \
    "${PG_VM_IMAGE_SHA:-}" "$(vm_ssh 'uname -r' 2>/dev/null || true)"
}
