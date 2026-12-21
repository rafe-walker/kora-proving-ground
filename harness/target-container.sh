#!/usr/bin/env bash
# Target: a long-running system container on the runner, with its own init.
#
#   container-alpine   Alpine 3.25 (musl, BusyBox, OpenRC as init)
#
# Source this; it defines t_up, t_run, t_collect, t_fetch, t_down, t_info.
#
# The root file system is Alpine's own minirootfs tarball: pinned version,
# pinned SHA-256, and its detached GPG signature checked against the pinned
# fingerprint of the Alpine release key. It is imported into Docker and gets
# OpenRC, BusyBox syslogd and bash on top.
#
# Logs: Alpine has no journald. BusyBox syslogd writes /var/log/messages in
# the container; the collector keeps the new lines as extra/ct-messages.log
# (detection source `file`), and the same lines are also echoed to the
# container's stdout, which Docker's journald log driver puts in the runner's
# journal (journal.jsonl, CONTAINER_NAME=pg-ct). The collector itself runs on
# the runner (journal, kernel, docker events, metrics), not in the container.

PG_CT_NAME=pg-ct
PG_CT_VERSION=3.25.1
PG_CT_TARBALL=alpine-minirootfs-$PG_CT_VERSION-x86_64.tar.gz
PG_CT_URL=https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/x86_64/$PG_CT_TARBALL
PG_CT_SHA256=b1382140c8e6c1b83d2aa7a1e2f1ea96d049110e9e75f79ea64af63ec0fa5a53
PG_CT_KEY_URL=https://alpinelinux.org/keys/ncopa.asc
PG_CT_KEY_FPR=0482D84022F52DF1C4E7CD43293ACD0907D9495A
PG_CT_WORK=${PG_CT_WORK:-$PG_ROOT/ct-work}

ct_exec() { docker exec "$PG_CT_NAME" "$@"; }

ct_fetch_rootfs() {
  local got gh status
  log "downloading $PG_CT_TARBALL"
  curl -fsSL --retry 5 --retry-delay 3 -o "$PG_CT_WORK/rootfs.tar.gz" "$PG_CT_URL"
  curl -fsSL --retry 5 --retry-delay 3 -o "$PG_CT_WORK/rootfs.tar.gz.asc" "$PG_CT_URL.asc"
  got=$(sha256sum "$PG_CT_WORK/rootfs.tar.gz" | awk '{print $1}')
  [[ $got == "$PG_CT_SHA256" ]] || die "minirootfs checksum mismatch: got $got"
  gh=$(mktemp -d)
  chmod 700 "$gh"
  curl -fsSL --retry 5 -o "$gh/key.asc" "$PG_CT_KEY_URL"
  gpg --homedir "$gh" --batch --quiet --import "$gh/key.asc" 2>/dev/null
  gpg --homedir "$gh" --batch --export "$PG_CT_KEY_FPR" >"$gh/pinned.gpg"
  [[ -s $gh/pinned.gpg ]] || die "the pinned Alpine key was not in $PG_CT_KEY_URL"
  status=$(gpgv --keyring "$gh/pinned.gpg" --status-fd 1 "$PG_CT_WORK/rootfs.tar.gz.asc" "$PG_CT_WORK/rootfs.tar.gz" 2>/dev/null) || true
  rm -rf "$gh"
  grep -q "VALIDSIG .*$PG_CT_KEY_FPR" <<<"$status" || die "bad or missing signature on the Alpine minirootfs"
  log "minirootfs checksum and signature are good"
}

t_up() {
  log "target: Alpine $PG_CT_VERSION system container with OpenRC"
  export DEBIAN_FRONTEND=noninteractive
  sudo hostnamectl set-hostname pg-runner || true
  sudo ln -sfn "$PG_ROOT" "$PG_REMOTE_HOME"
  sudo mkdir -p "$PG_REMOTE_OUT"
  mkdir -p "$PG_CT_WORK"
  sudo apt-get update -qq
  sudo apt-get install -y -qq gpg gpgv >/dev/null
  ct_fetch_rootfs
  docker import "$PG_CT_WORK/rootfs.tar.gz" "pg-alpine-rootfs:$PG_CT_VERSION" >/dev/null
  cat >"$PG_CT_WORK/Dockerfile" <<DF
FROM pg-alpine-rootfs:$PG_CT_VERSION
RUN apk add --no-cache openrc busybox-openrc bash coreutils procps \\
 && sed -i -e 's/^#\\?rc_sys=.*/rc_sys="docker"/' -e 's/^#\\?rc_logger=.*/rc_logger="YES"/' /etc/rc.conf \\
 && sed -i -e '/getty/d' /etc/inittab \\
 && rc-update add syslog boot \\
 && mkdir -p /run/openrc && touch /run/openrc/softlevel
CMD ["/sbin/init"]
DF
  log "building the OpenRC image"
  docker build -q -t pg-alpine:pg "$PG_CT_WORK" >/dev/null
  docker run -d --name "$PG_CT_NAME" --hostname "$PG_CT_NAME" --privileged \
    --log-driver journald --log-opt tag=pg-ct \
    -v "$PG_ROOT:/opt/pg:ro" pg-alpine:pg >/dev/null
  local i
  for i in $(seq 1 30); do
    ct_exec sh -c 'rc-status default >/dev/null 2>&1 && pgrep syslogd >/dev/null' && break
    sleep 1
    [[ $i -lt 30 ]] || die "OpenRC never reached the default runlevel with syslogd"
  done
  ct_exec sh -c 'cat /etc/alpine-release; rc-status --runlevel; rc-status' >&2 || true
}

# Run a shell snippet as root inside the container, with a time cap.
t_run() {
  local cap=${PG_STEP_CAP:-300}
  printf '%s\n' "$1" | docker exec -i "$PG_CT_NAME" sh -c 'cat > /tmp/pg-step.sh'
  timeout "$cap" docker exec "$PG_CT_NAME" timeout "$cap" bash -euo pipefail /tmp/pg-step.sh </dev/null
}

# The collector runs on the runner; the container's syslog is kept as a file
# and echoed into the journal through Docker's log driver.
t_collect() { # start|stop
  case $1 in
  start)
    ct_exec sh -c 'touch /var/log/messages; wc -l < /var/log/messages > /var/tmp/pg-messages.lines'
    docker exec -d "$PG_CT_NAME" sh -c 'exec tail -F -n0 /var/log/messages > /proc/1/fd/1 2>/dev/null'
    sudo env PG_TENTACLE_BIN="${PG_TENTACLE_BIN:-}" PG_TENTACLE_ROLES="${PG_TENTACLE_ROLES:-}" "$PG_REMOTE_HOME/harness/collector.sh" start "$PG_REMOTE_OUT"
    ;;
  stop)
    sudo "$PG_REMOTE_HOME/harness/collector.sh" stop "$PG_REMOTE_OUT"
    ct_exec sh -c 'tail -n +$(( $(cat /var/tmp/pg-messages.lines) + 1 )) /var/log/messages' |
      sudo tee "$PG_REMOTE_OUT/extra/ct-messages.log" >/dev/null || true
    ct_exec sh -c 'cat /etc/alpine-release; uname -srm' | sudo tee "$PG_REMOTE_OUT/extra/ct-system.txt" >/dev/null || true
    ;;
  esac
}

t_fetch() { # remote dir -> local dir
  sudo chown -R "$(id -u):$(id -g)" "$1"
  cp -a "$1/." "$2/"
}

t_down() { docker rm -f "$PG_CT_NAME" >/dev/null 2>&1 || true; }

t_info() {
  printf '{"kind":"container","distro":"alpine","image":"%s","image_sha256":"%s","init":"openrc","libc":"musl"}' \
    "${PG_CT_TARBALL%.tar.gz}" "$PG_CT_SHA256"
}
