#!/usr/bin/env bash
# auditd for the security scenarios, with its log forwarded into the journal
# (tag audit-log) so the collector sees audit records.
#
#   auditd.sh start             install, start, forward audit.log to the journal
#   auditd.sh rule ARGS...      auditctl ARGS (a rule), failures are logged not fatal
#   auditd.sh stop              remove rules, stop the forwarder
set -euo pipefail

case ${1:?usage: auditd.sh start|rule|stop} in
start)
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq auditd >/dev/null
  systemctl start auditd
  for _ in $(seq 1 20); do
    [[ -e /var/log/audit/audit.log ]] && break
    sleep 0.5
  done
  auditctl -D >/dev/null || true
  setsid -f bash -c 'tail -n0 -F /var/log/audit/audit.log 2>/dev/null | systemd-cat -t audit-log' </dev/null >/dev/null 2>&1
  sleep 1
  ;;
rule)
  shift
  auditctl "$@" || echo "auditctl $* failed" >&2
  ;;
stop)
  auditctl -D >/dev/null 2>&1 || true
  pkill -f 'tail -n0 -F /var/log/audit/audit.log' 2>/dev/null || true
  systemctl stop auditd 2>/dev/null || true
  ;;
*)
  exit 2
  ;;
esac
