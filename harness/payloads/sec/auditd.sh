#!/usr/bin/env bash
# auditd for the security scenarios, with its log forwarded into the journal
# (tag audit-log) so the collector sees audit records.
#
#   auditd.sh start             install, start, forward audit.log to the journal
#   auditd.sh rule ARGS...      auditctl ARGS (a rule), failures are logged not fatal
#   auditd.sh status            log the state of auditd and the rules (tag pg-audit-status)
#   auditd.sh stop              remove rules, stop the forwarder
set -euo pipefail

case ${1:?usage: auditd.sh start|rule|stop} in
start)
  # cloud-init or apt timers may still hold the dpkg lock on a fresh VM.
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq -o DPkg::Lock::Timeout=300 auditd >/dev/null
  systemctl start auditd
  for _ in $(seq 1 20); do
    [[ -e /var/log/audit/audit.log ]] && break
    sleep 0.5
  done
  auditctl -D >/dev/null || true
  # A transient unit survives the end of this step; its output goes to the journal as audit-log.
  systemd-run --quiet --unit=pg-audit-fwd -p SyslogIdentifier=audit-log tail -n0 -F /var/log/audit/audit.log
  sleep 1
  { systemctl is-active auditd pg-audit-fwd; auditctl -s; } 2>&1 | tee /dev/stderr | systemd-cat -t pg-audit-status || true
  ;;
rule)
  shift
  read -r -a words <<<"$*" # a rule may arrive as one quoted string
  auditctl "${words[@]}" || echo "auditctl $* failed" >&2
  ;;
status)
  { systemctl is-active auditd pg-audit-fwd; auditctl -s; auditctl -l; } 2>&1 | tee /dev/stderr | systemd-cat -t pg-audit-status || true
  ;;
stop)
  auditctl -D >/dev/null 2>&1 || true
  systemctl stop pg-audit-fwd 2>/dev/null || true
  systemctl stop auditd 2>/dev/null || true
  ;;
*)
  exit 2
  ;;
esac
