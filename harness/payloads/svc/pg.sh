#!/usr/bin/env bash
# PostgreSQL helpers for the service scenarios (Debian/Ubuntu cluster layout).
#
#   pg.sh cluster          print "VERSION NAME" of the first cluster
#   pg.sh log              print the main cluster's log file
#   pg.sh start | stop     start or stop the main cluster
#   pg.sh psql ARGS...     psql as postgres on the main cluster
set -euo pipefail

first() { pg_lsclusters -h | awk 'NR==1 {print $1, $2}'; }
cmd=${1:?usage: pg.sh cluster|log|start|stop|psql}
shift
if [[ -z $(first) ]]; then
  pg_createcluster "$(find /usr/lib/postgresql -mindepth 1 -maxdepth 1 -printf '%f\n' | sort -V | tail -n 1)" main >/dev/null
fi
read -r ver name < <(first)

case $cmd in
cluster) echo "$ver $name" ;;
log) echo "/var/log/postgresql/postgresql-$ver-$name.log" ;;
start)
  systemctl start "postgresql@$ver-$name.service"
  for _ in $(seq 1 30); do
    runuser -u postgres -- pg_isready -q && exit 0
    sleep 1
  done
  exit 1
  ;;
stop) systemctl stop "postgresql@$ver-$name.service" || true ;;
psql) runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 "$@" ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
