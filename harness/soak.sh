#!/usr/bin/env bash
# The soak: the real Tentacle on one quiet machine for an hour or two, with our own routine work
# going on around it and two disks that change slowly. Runs as root on a GitHub runner.
#
#   soak.sh DIR MINUTES TENTACLE_BIN
#
# Writes DIR/tentacle.jsonl (the Tentacle's own --out file), DIR/soak-timeline.jsonl (what this
# script did and when, UTC) and DIR/extra/*. forge/soak_score.py scores the two. Nothing here reads
# a secret. FT-1379 step 2. See docs/soak.md.
#
# Timeline (minutes from the start): 0 to 10 warm-up; 10 to MINUTES-20 the slow fill climbs from about
# 35% to about 88%; the sawtooth disk fills to 85% and is emptied every 10 minutes; every 15 minutes
# from minute 15 one piece of our own routine work runs (apt, a finished one-off job, a stand-in for
# the Tentacle's own update, a drive unmounted on purpose). Everything else is quiet.
set -euo pipefail

dir=${1:?usage: soak.sh DIR MINUTES TENTACLE_BIN}
minutes=${2:?usage: soak.sh DIR MINUTES TENTACLE_BIN}
bin=${3:?usage: soak.sh DIR MINUTES TENTACLE_BIN}
[[ $minutes -ge 60 ]] || { echo "soak needs at least 60 minutes (the Tentacle's trend needs 6 points, 10 minutes apart)" >&2; exit 2; }

mkdir -p "$dir/extra"
timeline=$dir/soak-timeline.jsonl
: >"$timeline"
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
mark() { # kind name [extra json fields]
  printf '{"kind":"%s","name":"%s","at_utc":"%s"%s}\n' "$1" "$2" "$(now)" "${3:+,$3}" >>"$timeline"
}

work=/var/tmp/pg-soak
mkdir -p "$work"
fill_mb=300
mkdisk() { # name
  local d=$work/$1.img m=/mnt/pg-$1
  truncate -s ${fill_mb}M "$d"
  mkfs.ext4 -q -F "$d"
  mkdir -p "$m"
  mount -o loop "$d" "$m"
}
mkdisk slowfill
mkdisk sawtooth
mkdisk ondemand
# Megabytes a disk can hold for a user: used + available, which is what the Tentacle's used_pct is a
# percentage of (an ext4 disk keeps 5% back for root, so df "size" would read about 5 points low).
usable_mb() { df -m --output=used,avail "$1" | tail -n 1 | awk '{print $1 + $2}'; }
slow_total=$(usable_mb /mnt/pg-slowfill)
saw_total=$(usable_mb /mnt/pg-sawtooth)
fill_to() { # mount total percent file
  local want=$(($2 * $3 / 100))
  # fallocate grows the file in place (dd would truncate first and the disk would dip)
  fallocate -l "${want}M" "$1/$4" 2>/dev/null || true
}

# Both disks start at 35% so the slow fill is one straight line with no step at the start.
fill_to /mnt/pg-slowfill "$slow_total" 35 fill.bin
fill_to /mnt/pg-sawtooth "$saw_total" 35 saw.bin

# A stand-in for the Tentacle's own service, restarted by the "update" piece of work.
systemd-run --quiet --unit pg-standin sleep infinity

cat >"$dir/extra/tentacle.toml" <<TOML
device = "pg"
mode = "warn"
roles = []
state_dir = "$work/tentacle-state"
log_dir = "$work/tentacle-log"
[collectors.network]
dns_names = ["example.com"]
TOML
mkdir -p "$work/tentacle-state" "$work/tentacle-log"
"$bin" check-config --config "$dir/extra/tentacle.toml" >"$dir/extra/check-config.txt" 2>&1 || { echo "tentacle config refused" >&2; cat "$dir/extra/check-config.txt" >&2; exit 3; }
mark start tentacle "\"version\":\"$("$bin" --version | head -n 1)\",\"minutes\":$minutes,\"slowfill_mount\":\"/mnt/pg-slowfill\",\"sawtooth_mount\":\"/mnt/pg-sawtooth\""
setsid nohup "$bin" --config "$dir/extra/tentacle.toml" --mode warn --out "$dir/tentacle.jsonl" >>"$dir/extra/tentacle.out" 2>>"$dir/extra/tentacle.err" </dev/null &
tpid=$!
echo "$tpid" >"$dir/extra/tentacle.pid"

start=$(date +%s)
elapsed_min() { echo $((($(date +%s) - start) / 60)); }
fill_start=10
fill_end=$((minutes - 20))
mark phase warmup_end_expected "\"minute\":$fill_start"
mark phase slowfill_start "\"expected_minute\":$fill_start"

piece=0
last_piece=-1
last_saw=-1
last_fill=-1
while :; do
  m=$(elapsed_min)
  [[ $m -lt $minutes ]] || break
  # slow fill: every 2 minutes, set the usage on the straight line from 40% to 92%
  if [[ $m -ge $fill_start && $m -le $fill_end && $((m % 2)) -eq 0 && $m -ne $last_fill ]]; then
    last_fill=$m
    pct=$((35 + 53 * (m - fill_start) / (fill_end - fill_start)))   # ends at 88%, still under the 95% line
    fill_to /mnt/pg-slowfill "$slow_total" "$pct" fill.bin
    mark fill slowfill "\"minute\":$m,\"percent\":$pct"
  fi
  # sawtooth: ramp for 8 minutes of every 10 (35% to 85%), then empty it
  if [[ $m -ne $last_saw && $m -ge 1 ]]; then
    last_saw=$m
    phase=$((m % 10))
    if [[ $phase -le 8 ]]; then
      pct=$((35 + 50 * phase / 8))
      fill_to /mnt/pg-sawtooth "$saw_total" "$pct" saw.bin
    else
      rm -f /mnt/pg-sawtooth/saw.bin
      sync
    fi
    mark fill sawtooth "\"minute\":$m,\"phase\":$phase"
  fi
  # our own routine work, one piece every 15 minutes from minute 15 (not in the last 15)
  if [[ $m -ge 15 && $m -le $((minutes - 15)) && $((m % 15)) -eq 0 && $m -ne $last_piece ]]; then
    last_piece=$m
    ran_ok=1
    case $((piece % 4)) in
    0) name=apt_install_remove
      mark work_start "$name"
      # a failed update, install or remove means the piece did not happen: it is marked "not run", never "quiet"
      if ! (export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq &&
          apt-get install -y -qq --no-install-recommends hello &&
          apt-get remove -y -qq hello) >>"$dir/extra/apt.log" 2>&1; then
        ran_ok=0
      fi
      ;;
    1) name=oneshot_job_finished
      mark work_start "$name"
      # a non-zero systemd-run (the unit failed or could not start) marks the piece "not run"
      systemd-run --quiet --wait --unit "pg-oneshot-$piece" /bin/sh -c 'sleep 3; exit 0' >>"$dir/extra/oneshot.log" 2>&1 || ran_ok=0
      ;;
    2) name=self_update_standin
      mark work_start "$name"
      systemd-run --quiet --wait --unit "pg-tentacle-update-$piece" /bin/sh -c 'systemctl restart pg-standin.service' >>"$dir/extra/update.log" 2>&1 || ran_ok=0
      ;;
    *) name=drive_unmounted_on_purpose
      mark work_start "$name"
      # a failed umount or a failed remount means the piece did not happen: "not run", never "quiet"
      umount /mnt/pg-ondemand >>"$dir/extra/umount.log" 2>&1 || ran_ok=0
      sleep 20
      mount -o loop "$work/ondemand.img" /mnt/pg-ondemand >>"$dir/extra/umount.log" 2>&1 || ran_ok=0
      ;;
    esac
    piece=$((piece + 1))
    if [[ $ran_ok -eq 1 ]]; then mark work_end "$name"; else mark work_end "$name" '"ran":false'; fi
  fi
  sleep 5
done

mark stop tentacle
if kill -0 "$tpid" 2>/dev/null; then echo alive >"$dir/extra/tentacle.alive_at_stop"; else echo dead >"$dir/extra/tentacle.alive_at_stop"; fi
kill "$tpid" 2>/dev/null || true
for _ in $(seq 1 24); do kill -0 "$tpid" 2>/dev/null || break; sleep 0.5; done
if kill -0 "$tpid" 2>/dev/null; then kill -9 "$tpid" 2>/dev/null || true; echo false >"$dir/extra/tentacle.exited_cleanly"; else echo true >"$dir/extra/tentacle.exited_cleanly"; fi
mark end soak
