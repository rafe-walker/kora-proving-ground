#!/usr/bin/env bash
# A throwaway local apt repository of tiny synthetic packages (Debian targets).
#
#   localrepo.sh pkg NAME VERSION [EXTRA_CONTROL_LINES] [PAYLOAD_MB]
#       build NAME_VERSION_all.deb into the repo; EXTRA_CONTROL_LINES are added
#       to DEBIAN/control as they are (use \n between lines), PAYLOAD_MB adds
#       an incompressible file of that size under /usr/share/NAME
#   localrepo.sh publish [file|http PORT]
#       index the repo and add it as an apt source (file: or a 127.0.0.1
#       web server), then apt-get update
#   localrepo.sh destroy
#       purge every pg-* package built here, remove the source and the repo
set -euo pipefail

repo=/var/tmp/pg-repo
src=/etc/apt/sources.list.d/pg-local.list
cmd=${1:?usage: localrepo.sh pkg|publish|destroy}

case $cmd in
pkg)
  name=${2:?name} ver=${3:?version} extra=${4:-} mb=${5:-0}
  d=$(mktemp -d)
  mkdir -p "$d/DEBIAN" "$d/usr/share/$name" "$repo"
  {
    printf 'Package: %s\nVersion: %s\nArchitecture: all\n' "$name" "$ver"
    printf 'Maintainer: Proving Ground <nobody@example.invalid>\n'
    [[ -z $extra ]] || printf '%b\n' "$extra"
    printf 'Description: synthetic test package %s\n' "$name"
  } >"$d/DEBIAN/control"
  echo "$name $ver" >"$d/usr/share/$name/version"
  if [[ $mb -gt 0 ]]; then
    head -c "$((mb * 1024 * 1024))" /dev/urandom >"$d/usr/share/$name/blob.bin"
  fi
  dpkg-deb -Znone --build "$d" "$repo/${name}_${ver}_all.deb" >/dev/null
  rm -rf "$d"
  ;;
publish)
  mode=${2:-file}
  command -v apt-ftparchive >/dev/null || apt-get install -y -qq -o DPkg::Lock::Timeout=300 apt-utils >/dev/null
  (cd "$repo" && apt-ftparchive packages . >Packages && apt-ftparchive release . >Release)
  if [[ $mode == http ]]; then
    port=${3:?port}
    if [[ ! -f /run/pg-repo-http.pid ]]; then
      setsid nohup python3 -m http.server "$port" --bind 127.0.0.1 --directory "$repo" \
        >/dev/null 2>&1 </dev/null &
      echo $! >/run/pg-repo-http.pid
      sleep 1
    fi
    echo "deb [trusted=yes] http://127.0.0.1:$port/ ./" >"$src"
  else
    echo "deb [trusted=yes] file:$repo ./" >"$src"
  fi
  apt-get update -qq -o Dir::Etc::sourcelist="$src" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0
  ;;
destroy)
  mapfile -t pkgs < <(dpkg-query -W -f '${Package} ${db:Status-Abbrev}\n' 'pg-*' 2>/dev/null | awk '$2 ~ /^[ih]/ {print $1}')
  if [[ ${#pkgs[@]} -gt 0 ]]; then
    apt-mark unhold "${pkgs[@]}" >/dev/null 2>&1 || true
    dpkg --purge --force-remove-reinstreq "${pkgs[@]}" >/dev/null 2>&1 || true
  fi
  if [[ -f /run/pg-repo-http.pid ]]; then
    kill "$(cat /run/pg-repo-http.pid)" 2>/dev/null || true
    rm -f /run/pg-repo-http.pid
  fi
  rm -f "$src"
  rm -rf "$repo"
  apt-get update -qq >/dev/null 2>&1 || true
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
