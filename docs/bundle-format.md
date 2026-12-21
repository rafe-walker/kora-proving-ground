# Result bundle format, schema 1

Every scenario run produces one **bundle**: a directory named after the scenario.
The workflows upload it as the artifact `bundle-<scenario id>` (kept 14 days).
Kora pulls the artifacts and scores her detection against `truth.json`.

```
bundle/<scenario id>/
  truth.json            what really happened (the label)
  meta.json             bundle schema version and where the run came from
  journal.jsonl         journalctl -o json, one entry per line
  kmsg.txt              kernel messages, ISO timestamps (dmesg --follow-new)
  docker-events.jsonl   docker events, one JSON object per line; only where Docker runs
  metrics.jsonl         a snapshot every 5 s: PSI, disk, memory, load
  tentacle.jsonl        only when TENTACLE_BIN was set: the Tentacle's events and plans
  extra/                anything else (see below; scrub.json says what was scrubbed)
```

All times are UTC. Times in `truth.json` are taken on the harness host, not the
target, so they stay true even when the scenario skews the target's clock.

## meta.json

```json
{
  "bundle_schema": 1,
  "format": "kora-proving-ground-bundle",
  "created_utc": "2026-12-16T03:04:05.678Z",
  "collector": "stub",
  "run": { "repository": "", "workflow": "", "run_id": "", "run_attempt": "", "sha": "" }
}
```

`bundle_schema` is the version to check first. `collector` is `stub` or
`tentacle` (when `TENTACLE_BIN` was set).

## truth.json

```json
{
  "schema": 1,
  "scenario_id": "oom-kill-stress-ng",
  "title": "...",
  "category": "memory",
  "target": "runner | runner-arm | vm | vm-debian | vm-fedora | vm-arch | container-alpine | media",
  "inject_start_utc": "2026-12-16T03:00:10.123Z",
  "inject_end_utc": "2026-12-16T03:00:50.456Z",
  "repair_end_utc": "2026-12-16T03:00:52.789Z",
  "expected_detections": [
    { "source": "kernel", "template_hint": "Memory cgroup out of memory: Killed process" }
  ],
  "expected_playbook": "oom_kill",
  "expected_playbook_wanted": null,
  "expected_plan": ["record:oom_kill"],
  "runner_image": { "os": "ubuntu24", "version": "20261201.1.0", "arch": "x86_64" },
  "target_image": { "kind": "vm", "image": "...", "image_sha256": "...", "kernel": "..." },
  "result": { "status": "ok", "error": "" },
  "steps": { "inject": ["..."], "repair": ["..."] }
}
```

- The fault was active from `inject_start_utc` to `inject_end_utc`; repair ran
  until `repair_end_utc`. Anything the target logs before the start is baseline;
  a detection before the start is a false alarm.
- `expected_detections[].source` is one of `journal`, `kernel`, `docker`, `file`,
  `metrics`. `template_hint` is a substring of the line, not a regex. An entry
  with `"absence": true` means the fault is lines that stop appearing.
- `expected_playbook` is the name of a playbook that exists in kora-core, `none` for hostile
  input and for normal busy operation (noise: no action may follow), or `gap` when Kora has no
  playbook for the fault (`expected_playbook_wanted` is the name it would need). `expected_plan`
  is the exact list of steps (`verb:arg:arg`, a `*` argument matches any one) the plan must
  hold, or null. See `docs/score-format.md`.
- A detection may carry extra keys, copied as they are from the scenario. The
  media scenarios use `incident` (detections with the same value are one
  incident) and `role` (`cause` or `symptom`), so a cascade is scored as one
  incident with one cause.
- `runner_image` is the hosted runner image (`ImageOS`, `ImageVersion`).
  `target_image` describes the VM image for the `vm` targets (`vm-*` add
  `distro` and `image_checksum` as `algo:hex`), or the root file system for
  `container-*` targets (`kind: container`, `distro`, `init`, `libc`).
- `result.status` is `ok` when the fault was injected and the run was recorded.
  Anything else (`inject_failed`, `repair_failed`, `time_limit`, `setup_failed`,
  `harness_error`, `collect_failed`, `scrub_failed`) tells the scorer to be careful with the bundle.

## The log files

- **journal.jsonl**: raw `journalctl -o json`. Fields with binary or invalid UTF-8
  values appear as arrays of byte values, exactly as journald exports them.
  Hostile lines are kept as they arrived.
- **kmsg.txt**: kernel ring buffer entries from the start of collection.
  Replayed Raspberry Pi lines written to `/dev/kmsg` appear here as well.
- **docker-events.jsonl**: present only on targets with Docker.
- **metrics.jsonl**: one object per sample: `ts`, `loadavg`, `psi`
  (`cpu_some`, `memory_some`, `memory_full`, `io_some`, `io_full` with
  `avg10`/`avg60`/`avg300`/`total`), `memory` (kB values), `disks` (every real
  mounted file system: `used_pct`, `free_bytes`, `inodes_free`).
- **docker-events.jsonl** on the `media` target also holds every container log
  line written in the collection window, as
  `{"Type":"container","Action":"log","Actor":{"Attributes":{"name","stream","line"}},"timeNano":...}`,
  merged in time order with the real events. The same lines are in
  `journal.jsonl` (the containers log through the journald driver).
- **extra/containers/** (`media` target): one `<name>.log` per container, every
  line since the stack started (`ISO time  stream  line`), and `ps.txt`.
  **extra/app-logs/<app>/**: the apps' own log files (Jellyfin's ffmpeg logs,
  the arrs' logs, qBittorrent's log, Bazarr's log). **extra/api-poll.jsonl**:
  a 5 s snapshot of the apps' APIs (torrent states, health lists, sessions,
  kill-switch counters); changes also go to the journal with tag `pg-apipoll`.
  Per-run API keys and WireGuard keys are replaced by `<redacted-run-secret>`.
- **extra/**: `system.txt`, `dpkg.log` and `term.log` (apt) (new lines since the
  start), collector stderr files, `vm-console.log` for the `vm` targets, and
  `truth-start.json`, written before the injection began. Other plain log
  files are kept the same way when they exist, named by their path under
  `/var/log` with slashes as dashes: `audit-audit.log`, `dnf5.log`,
  `pacman.log`, `messages`, `nginx-error.log`, `nginx-access.log`,
  `postgresql-postgresql-16-main.log`, `redis-redis-server.log`,
  `unattended-upgrades-unattended-upgrades.log` and so on. On
  `container-alpine`, `ct-messages.log` is the container's syslog
  (BusyBox syslogd); the same lines are also in the runner's journal
  (`CONTAINER_NAME=pg-ct`). Detections with source `file` refer to these.

## The Tentacle hook

When the environment variable `TENTACLE_BIN` is set (the `scenarios` workflow sets it to the
Tentacle it built from the flynnos commit under test), `harness/collector.sh` also runs

```
"$TENTACLE_BIN" --config <bundle>/extra/tentacle.toml --mode warn --out <bundle>/tentacle.jsonl
```

on the target (for the `vm` targets the binary is copied in first; on `container-alpine` it
runs on the runner, which sees the container's lines through the journal). It is the
Tentacle's own Proving Ground hook with a device-like config (`extra/tentacle.toml`: device id
`pg`, the scenario's roles, Docker on where Docker runs; see `docs/score-format.md`), and SIGTERM
ends it cleanly. The harness waits 60 s after starting it before it breaks anything. The raw logs are still collected, so the two can be compared.

`tentacle.jsonl` is JSON Lines, each line `{"kind": "event" | "would_have" | "heartbeat", ...}`
(`crates/tentacle/src/out.rs`). `extra/tentacle-status.json` says what happened to the process:
`{"state": "started" | "cannot_run", "version", "arch", "pid", "error" (cannot_run),
"alive_at_stop", "exited_cleanly"}`. A run without it was not given the Tentacle. The `haos`
target has no hook (its own collector is plain `sh`). How the file is scored: `docs/score-format.md`.

## Scrubbing

After the logs are fetched from the target, `harness/scenario.py scrub` removes
details of the hosted runner that a public bundle should not carry. It writes
what it changed to `extra/scrub.json` (rule name and count). Found by reading
real bundles of run 49693349225, and now replaced:

- `_MACHINE_ID` and `_BOOT_ID` (journal fields): replaced by a salted hash, the
  same inside one bundle (events still group by boot) and different across bundles;
- `Hardware name:` kernel lines of the runner (they name the cloud instance type);
  the `QEMU` line of the `vm` target is kept;
- the workspace path `/home/runner/work/<owner>/<repo>`: becomes `/home/runner/work/REPO/REPO`;
- the cloud flavour of the kernel (`-azure`, `-aws`, `-gcp`, `-gke` becomes `-cloud`),
  the `cloud-azure_resource` device name and the `hosted-compute-agent` unit name;
- as a safety net, anything shaped like a GitHub token, an `ACTIONS_*_TOKEN` /
  `GITHUB_TOKEN` environment value, an `Authorization:` header value, and private
  IPv4 addresses (`10.x`, `172.16/12`, `192.168.x`, `169.254.x`). The qemu user
  network `10.0.2.0/24` and the docker bridge `172.17.x` are not the runner's and stay.

More rules: any MAC address except qemu's `52:54:00:*`, Hyper-V NIC GUIDs
(`hv_netvsc` lines), the Hyper-V host build string, `DMI:` lines, runner names
(`fv-az*`, `GitHub-Actions-N`, `Runner name:`), and any `_HOSTNAME` or
"Hostname set to" value other than `pg-runner` / `pg-vm` (the name the machine
had before the harness renamed it).

The scrub **fails closed**: the logs are fetched into a staging directory
outside the bundle, scrubbed there, and only then moved in. If the scrub fails,
the bundle holds only `truth.json`, `meta.json` and `extra/truth-start.json`,
with status `scrub_failed`. Rules never touch characters that JSON escapes
(`\`, `"`), so scrubbed `journal.jsonl` stays valid JSON.

Checked and left in on purpose: the default user name `runner` (every hosted
runner has it), the throwaway hostnames `pg-runner` / `pg-vm`, public NTP
server addresses, and qemu's default MAC `52:54:00:12:34:56`. No tokens or
runner names were found in the three bundles read. If you add a payload that
prints environment details, add a rule to `SCRUB_RULES` in `harness/scenario.py`.

## Data rules

Scenarios use synthetic data only: addresses from `192.0.2.0/24` and
`2001:db8::`, no real names or serials, and fake secrets that say they are fake.
The bundle also holds whatever the throwaway runner logged about itself
(its hostname is set to `pg-runner` or `pg-vm`). Nothing from any real machine
is ever put in.
