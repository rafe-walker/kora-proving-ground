#!/usr/bin/env bash
# Target: a full KVM virtual machine booted from another distro's cloud image.
#
#   vm-debian   Debian 13 (trixie) genericcloud
#   vm-fedora   Fedora Cloud 45 (SELinux enforcing)
#   vm-arch     Arch Linux cloud image
#
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info. It reuses the
# ssh, KVM, fetch and shutdown helpers of target-vm.sh and only replaces the
# boot and the image handling.
#
# Every image is pinned: the version is in the URL and its checksum is written
# here, so a changed file fails the run. Where the distro signs its checksum
# file (Fedora, Arch), that signature is checked too, against a pinned key
# fingerprint. Debian publishes no signature for its cloud images, so the
# pinned SHA-512 is the check there.
#
# Two extras over target-vm.sh, both for scenarios that reboot the guest:
# - the serial console is a socket (with a log file), so the harness can type
#   at an emergency shell: vm_serial_send, vm_wait_console;
# - a step whose first line is `#host` runs on the runner, not in the VM, with
#   these helpers available (and vm_wait_ssh for after a reboot).

# shellcheck source=target-vm.sh
source "$PG_HARNESS/target-vm.sh"

PG_VM_DISTRO=${PG_VM_DISTRO:-${target#vm-}}
export PG_VM_DISTRO

case $PG_VM_DISTRO in
debian)
  PG_VM_IMAGE_LABEL=debian-13-genericcloud-amd64-20261209-2687
  PG_VM_IMAGE_SRC=https://cloud.debian.org/images/cloud/trixie/20261209-2687/debian-13-genericcloud-amd64-20261209-2687.qcow2
  PG_VM_IMAGE_ALGO=sha512
  PG_VM_IMAGE_SUM=5edd7292735159fc16780bd3a4316e35a3efd1cfd0bf4f8696ebb59142c764d793a4b274bbae704c7cf63b8de8dc8bff03ac8ec2c4f6e1d5e7bd0d13607afb9b
  ;;
fedora)
  PG_VM_IMAGE_LABEL=Fedora-Cloud-Base-Generic-45-1.4.x86_64
  PG_VM_IMAGE_SRC=https://download.fedoraproject.org/pub/fedora/linux/releases/45/Cloud/x86_64/images/Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2
  PG_VM_IMAGE_ALGO=sha256
  PG_VM_IMAGE_SUM=50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0
  # The CHECKSUM file is clearsigned with the Fedora 45 key.
  PG_VM_SUMS_URL=https://download.fedoraproject.org/pub/fedora/linux/releases/45/Cloud/x86_64/images/Fedora-Cloud-45-1.4-x86_64-CHECKSUM
  PG_VM_SIG_URL=""
  PG_VM_KEY_URL=https://fedoraproject.org/fedora.gpg
  PG_VM_KEY_FPR=4F50A6114CD5C6976A7F1179655A4B02F577861E
  ;;
arch)
  PG_VM_IMAGE_LABEL=Arch-Linux-x86_64-cloudimg-20261201.633489
  PG_VM_IMAGE_SRC=https://geo.mirror.pkgbuild.com/images/v20261201.633489/Arch-Linux-x86_64-cloudimg-20261201.633489.qcow2
  PG_VM_IMAGE_ALGO=sha256
  PG_VM_IMAGE_SUM=5f4797b16fa8a3eb8a0fcb1bb14ba779e5f229122a23c605715ad43a4d57f361
  PG_VM_SUMS_URL=$PG_VM_IMAGE_SRC.SHA256
  PG_VM_SIG_URL=$PG_VM_IMAGE_SRC.SHA256.sig
  PG_VM_KEY_URL="https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x656E4C5AC1CC3B86E539D97E343635A6859A9174"
  PG_VM_KEY_FPR=656E4C5AC1CC3B86E539D97E343635A6859A9174
  ;;
*) die "unknown distro for the vm target: $PG_VM_DISTRO" ;;
esac

# Check a signed checksum file against one pinned key fingerprint.
# usage: vm_verify_sig DATA_FILE [DETACHED_SIG]
vm_verify_sig() {
  local data=$1 sig=${2:-} gh status
  gh=$(mktemp -d)
  chmod 700 "$gh"
  curl -fsSL --retry 5 --retry-delay 3 -o "$gh/key.asc" "$PG_VM_KEY_URL"
  gpg --homedir "$gh" --batch --quiet --import "$gh/key.asc" 2>/dev/null
  gpg --homedir "$gh" --batch --export "$PG_VM_KEY_FPR" >"$gh/pinned.gpg"
  [[ -s $gh/pinned.gpg ]] || die "the pinned signing key $PG_VM_KEY_FPR was not in $PG_VM_KEY_URL"
  if [[ -n $sig ]]; then
    status=$(gpgv --keyring "$gh/pinned.gpg" --status-fd 1 "$sig" "$data" 2>/dev/null) || true
  else
    status=$(gpgv --keyring "$gh/pinned.gpg" --status-fd 1 "$data" 2>/dev/null) || true
  fi
  rm -rf "$gh"
  grep -q "^\[GNUPG:\] VALIDSIG $PG_VM_KEY_FPR " <<<"$status" ||
    grep -qE "^\[GNUPG:\] VALIDSIG [0-9A-F]+ .* $PG_VM_KEY_FPR\$" <<<"$status" ||
    die "bad or missing signature on the checksum file (want key $PG_VM_KEY_FPR)"
  log "checksum file signature is good (key $PG_VM_KEY_FPR)"
}

vm_fetch_image() {
  local name got
  name=$(basename "$PG_VM_IMAGE_SRC")
  log "downloading $name"
  curl -fsSL --retry 5 --retry-delay 3 -o base.img "$PG_VM_IMAGE_SRC"
  got=$("${PG_VM_IMAGE_ALGO}sum" base.img | awk '{print $1}')
  [[ $got == "$PG_VM_IMAGE_SUM" ]] || die "image checksum mismatch: got $got"
  if [[ -n ${PG_VM_SUMS_URL:-} ]]; then
    curl -fsSL --retry 5 -o sums "$PG_VM_SUMS_URL"
    if [[ -n ${PG_VM_SIG_URL:-} ]]; then
      curl -fsSL --retry 5 -o sums.sig "$PG_VM_SIG_URL"
      vm_verify_sig sums sums.sig
    else
      vm_verify_sig sums
    fi
    grep -q "$PG_VM_IMAGE_SUM" sums || die "the signed checksum file does not list the pinned checksum"
  fi
  PG_VM_IMAGE_SHA=$got
  export PG_VM_IMAGE_SHA
}

# Type a line at the serial console (an emergency shell, a login prompt).
vm_serial_send() { # text
  printf '%s\r' "$1" | socat -t 2 - "UNIX-CONNECT:$PG_VM_WORK/serial.sock"
  sleep 1
}

# Wait until the console log shows a pattern (extended regex).
vm_wait_console() { # pattern seconds
  local i
  for i in $(seq 1 "${2:-120}"); do
    grep -aqE "$1" "$PG_VM_WORK/console.log" 2>/dev/null && return 0
    sleep 1
  done
  log "console never showed: $1"
  return 1
}

vm_wait_ssh() { # seconds
  local i
  for i in $(seq 1 $((${1:-300} / 4))); do
    PG_SSH_TIMEOUT=30 vm_ssh true 2>/dev/null && return 0
    sleep 4
  done
  log "VM did not come back on ssh"
  return 1
}

t_up() {
  log "target: KVM virtual machine ($PG_VM_IMAGE_LABEL)"
  export DEBIAN_FRONTEND=noninteractive
  vm_enable_kvm
  sudo apt-get update -qq
  sudo apt-get install -y -qq qemu-system-x86 qemu-utils cloud-image-utils openssh-client socat gpg gpgv >/dev/null
  mkdir -p "$PG_VM_WORK"
  cd "$PG_VM_WORK" || die "cannot enter $PG_VM_WORK"
  vm_fetch_image

  qemu-img create -q -f qcow2 -F qcow2 -b base.img vm.qcow2 12G
  ssh-keygen -q -t ed25519 -N '' -C pg-run -f id_ed25519
  local pub
  pub=$(cat id_ed25519.pub)
  # No package installs here: every image already has python3 (cloud-init),
  # journalctl and dmesg, which is all the collector needs. Scenarios install
  # what they use in their setup steps.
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
UD
  printf 'instance-id: pg-%s\nlocal-hostname: pg-vm\n' "$(date -u +%s)" >meta-data
  cloud-localds seed.img user-data meta-data

  log "booting the VM"
  : >console.log
  qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 4096 -rtc base=utc \
    -display none \
    -chardev "socket,id=ser0,path=$PG_VM_WORK/serial.sock,server=on,wait=off,logfile=$PG_VM_WORK/console.log,logappend=on" \
    -serial chardev:ser0 \
    -daemonize -pidfile "$PG_VM_WORK/qemu.pid" \
    -drive "file=vm.qcow2,if=virtio,format=qcow2" \
    -drive "file=seed.img,if=virtio,format=raw" \
    -device virtio-rng-pci \
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$PG_VM_PORT-:22" \
    -device virtio-net-pci,netdev=n0

  vm_wait_ssh 400 || die "VM never accepted ssh"
  log "VM is up; waiting for cloud-init"
  PG_SSH_TIMEOUT=900 vm_ssh 'sudo cloud-init status --wait' >/dev/null || log "cloud-init reported a problem"
  vm_ssh 'grep -E "^(PRETTY_NAME)=" /etc/os-release; uname -r; cat /proc/cmdline' >&2 || true
  if [[ $PG_VM_DISTRO == fedora ]]; then
    vm_ssh 'getenforce' >&2 || true
  fi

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

# Run a step: inside the VM as root (the normal case), or on the runner when
# its first line is `#host`. Both have the same time cap.
t_run() {
  local cap=${PG_STEP_CAP:-300}
  if [[ $1 == '#host'* ]]; then
    timeout "$cap" bash -euo pipefail -c "source '$PG_HARNESS/lib.sh'; target=vm-$PG_VM_DISTRO; source '$PG_HARNESS/target-vm-distro.sh'; $1" </dev/null
    return
  fi
  printf '%s\n' "$1" | vm_ssh 'cat > /tmp/pg-step.sh'
  PG_SSH_TIMEOUT=$((cap + 60)) vm_ssh "sudo timeout $cap env DEBIAN_FRONTEND=noninteractive bash -euo pipefail /tmp/pg-step.sh </dev/null" </dev/null
}

t_info() {
  printf '{"kind":"vm","distro":"%s","image":"%s","image_sha256":"%s","image_checksum":"%s:%s","kernel":"%s"}' \
    "$PG_VM_DISTRO" "$PG_VM_IMAGE_LABEL" \
    "$([[ $PG_VM_IMAGE_ALGO == sha256 ]] && echo "${PG_VM_IMAGE_SHA:-}")" \
    "$PG_VM_IMAGE_ALGO" "${PG_VM_IMAGE_SHA:-}" \
    "$(vm_ssh 'uname -r' 2>/dev/null || true)"
}
