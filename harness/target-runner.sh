#!/usr/bin/env bash
# Target: the hosted runner itself (ubuntu-24.04 or ubuntu-24.04-arm).
# Source this; it defines t_up, t_run, t_fetch, t_down, t_info.

t_up() {
  log "target: the runner itself ($(uname -m))"
  export DEBIAN_FRONTEND=noninteractive
  sudo hostnamectl set-hostname pg-runner || true
  sudo ln -sfn "$PG_ROOT" "$PG_REMOTE_HOME"
  sudo mkdir -p "$PG_REMOTE_OUT"
  local pkgs=(stress-ng)
  if [[ -n ${PG_PACKAGES:-} ]]; then read -r -a extra <<<"$PG_PACKAGES" && pkgs+=("${extra[@]}"); fi
  # A third-party list on the runner image (packages.microsoft.com gave 403
  # on 2026-12-16) can fail `apt-get update` while the Ubuntu archive is
  # fine. Retry, then go on: install fails by itself if a package is
  # really unreachable.
  local i
  for i in 1 2 3; do
    sudo apt-get update -qq && break
    log "apt-get update failed (try $i of 3)"
    sleep $((i * 10))
  done
  sudo apt-get install -y -qq -o DPkg::Lock::Timeout=300 "${pkgs[@]}" >/dev/null
}

# Run a shell snippet as root on the target, with a time cap.
t_run() {
  local script rc=0 cap=${PG_STEP_CAP:-300}
  script=$(mktemp)
  printf '%s\n' "$1" >"$script"
  sudo timeout "$cap" env DEBIAN_FRONTEND=noninteractive bash -euo pipefail "$script" </dev/null || rc=$?
  rm -f "$script"
  return $rc
}

t_fetch() { # remote dir -> local dir
  sudo chown -R "$(id -u):$(id -g)" "$1"
  cp -a "$1/." "$2/"
}

t_down() { :; }

t_info() { printf '{"kind":"runner","arch":"%s"}' "$(uname -m)"; }
