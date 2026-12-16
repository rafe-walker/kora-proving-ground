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
  sudo apt-get update -qq
  sudo apt-get install -y -qq "${pkgs[@]}" >/dev/null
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
