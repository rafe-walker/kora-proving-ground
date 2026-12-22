# Forge job D: log-dialect fuzzing

Workflow: `.github/workflows/forge-dialect-fuzz.yml`. Ticket: FT-1139 (epic FT-812).

Real software words the same fault differently across versions and distros.
Kora's playbooks match with globs on the message, so a small change in wording
could make a playbook go blind. This job measures that.

1. **prep** (x64): builds `forge/dialect/filter` (a tiny Rust program over
   kora-core's `Planner::matching`, at the commit in `pins.json`). `seeds.py` reads
   the known fault lines from kora-core's own `tests/playbooks.rs` (text only,
   nothing is compiled from it). `baseline.py` keeps log-sourced seeds that Kora
   matches today with their own playbook.
2. **generate** (arm64, max 2 at once): a pinned model writes rewrites of each seed
   in four styles (other wording, field order and extra fields, a syslog prefix with
   timestamp and host, a different locale style). Output is data only.
3. **judge** (x64, no model): a rewrite must keep at least half of the original's
   numbers, device names and paths (fidelity gate, so it still reports the same
   fault). A second, **context gate** (`context.json`) drops a rewrite that lost all
   the tool words of its playbook (for example `openrc`, `rc-service`, `init.d` for the
   OpenRC playbooks, `apk`, `apkindex`, `alpine` for the Alpine ones): "Critical error:
   application crashed" is no longer an OpenRC fault, so Kora rightly ignores it. These
   are counted separately as `context_dropped` on the board and are never misses. Only
   playbooks listed in `context.json` are gated; add one only when its seeds carry a
   clear tool word. Then the real matcher decides: **detected** means the seed's playbook is
   among the playbooks that match. The label is known by construction, so a miss is a
   recorded weakness. Score per playbook is the detected share with a Wilson interval,
   plus the weakest style and the list of brittle rewrites.
4. **publish** (only job that writes, `issues: write`): one rolling issue labelled
   `forge`, rewritten each run, never closed by Forge.

What a score means: it is robustness to *plausible rewordings by a small model*,
not proof about real distros. A low score points at a glob worth a second look.

Budget: at most 6 Forge jobs at once. Job A uses 4; this job uses 2 for generate, Sunday
04:30 Phoenix.
