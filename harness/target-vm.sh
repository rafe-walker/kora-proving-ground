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

# Every ssh call also has an outer timeout, so a hung connection cannot stall the run.
# Callers that expect to run long set PG_SSH_TIMEOUT (seconds) for the call.
vm_ssh() { timeout -k 10 "${PG_SSH_TIMEOUT:-300}" ssh "${vm_ssh_opts[@]}" "$PG_VM_USER@127.0.0.1" "$@"; }

# Check SHA256SUMS against Ubuntu's detached signature, with the signing key
# fetched by its pinned fingerprint (harness/ubuntu-cloud-image-key.fpr).
vm_verify_sums() {
  local fpr gnupg status i got=0 have
  fpr=$(grep -vE '^[[:space:]]*(#|$)' "$PG_HARNESS/ubuntu-cloud-image-key.fpr" | tr -d '[:space:]')
  [[ $fpr =~ ^[0-9A-F]{40}$ ]] || die "the pinned signing key fingerprint is malformed"
  curl -fsSL --retry 5 -o SHA256SUMS.gpg "$PG_VM_IMAGE_URL/SHA256SUMS.gpg"
  gnupg=$(mktemp -d)
  chmod 700 "$gnupg"
  for i in 1 2 3 4 5; do
    if GNUPGHOME=$gnupg timeout 60 gpg --batch --quiet --keyserver hkps://keyserver.ubuntu.com --recv-keys "$fpr" >/dev/null 2>&1; then
      got=1
      break
    fi
    sleep 5
  done
  [[ $got -eq 1 ]] || die "could not fetch signing key $fpr from keyserver.ubuntu.com"
  have=$(GNUPGHOME=$gnupg gpg --batch --with-colons --fingerprint "$fpr" | awk -F: '$1=="fpr" {print $10; exit}')
  [[ $have == "$fpr" ]] || die "the keyserver returned a key with another fingerprint"
  status=$(GNUPGHOME=$gnupg gpg --batch --status-fd 1 --verify SHA256SUMS.gpg SHA256SUMS 2>/dev/null) ||
    die "SHA256SUMS signature check failed"
  grep -q "^\[GNUPG:\] VALIDSIG $fpr " <<<"$status" || die "SHA256SUMS is not signed by the pinned key"
  if grep -qE '^\[GNUPG:\] (EXPKEYSIG|REVKEYSIG|EXPSIG|BADSIG|ERRSIG)' <<<"$status"; then
    die "SHA256SUMS signature has a bad, expired or revoked status"
  fi
  rm -rf "$gnupg"
  log "SHA256SUMS signature verified (key $fpr)"
}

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
  # apt on a fresh runner sometimes fails once (status 100): try three times.
  local try
  for try in 1 2 3; do
    sudo apt-get update -qq &&
      sudo apt-get install -y -qq qemu-system-x86 qemu-utils cloud-image-utils openssh-client gnupg dirmngr >/dev/null && break
    [[ $try -lt 3 ]] || die "apt could not install the VM tools"
    sleep 10
  done
  mkdir -p "$PG_VM_WORK"
  cd "$PG_VM_WORK" || die "cannot enter $PG_VM_WORK"

  log "downloading the cloud image"
  curl -fsSL --retry 5 --retry-delay 3 -o base.img "$PG_VM_IMAGE_URL/$PG_VM_IMAGE_NAME"
  curl -fsSL --retry 5 -o SHA256SUMS "$PG_VM_IMAGE_URL/SHA256SUMS"
  vm_verify_sums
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
    PG_SSH_TIMEOUT=30 vm_ssh true 2>/dev/null && break
    sleep 4
    [[ $i -lt 90 ]] || die "VM never accepted ssh"
  done
  log "VM is up; waiting for cloud-init"
  PG_SSH_TIMEOUT=900 vm_ssh 'sudo cloud-init status --wait' >/dev/null || log "cloud-init reported a problem"

  # The kernel modules the disk scenarios need; the cloud kernel may keep them in -extra.
  vm_ssh 'sudo modprobe -n scsi_debug && sudo modprobe -n dm_flakey' >/dev/null 2>&1 ||
    PG_SSH_TIMEOUT=600 vm_ssh 'sudo apt-get install -y -qq "linux-modules-extra-$(uname -r)"' >/dev/null || true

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
  # ssh must not read the caller's stdin, or it swallows the steps still to come.
  PG_SSH_TIMEOUT=$((cap + 60)) vm_ssh "sudo timeout $cap env DEBIAN_FRONTEND=noninteractive bash -euo pipefail /tmp/pg-step.sh </dev/null" </dev/null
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
