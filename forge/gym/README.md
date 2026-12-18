# Forge job F: the repair gym

Workflow: `.github/workflows/forge-repair-gym.yml`. Ticket: FT-1140 (epic FT-812).

Today Kora only says what she *would* do. Before anything is trusted at home, a
repair should have worked many times somewhere safe. The gym is that place, and
it feeds the FT-789 warn-mode review with evidence. It never switches anything to
enforce.

1. **prep**: builds `forge/gym/filter`, a tiny Rust program over tentacle-act's
   own `allow::plan` (the function the root helper uses), at the flynnos commit in
   `pins.json`, and checks it accepts an allowed step and refuses a verb that is not
   on the list and a protected unit (`sshd`).
2. **generate** (arm64, max 2 at once): a pinned model writes repair sequences as
   JSON for each case, from the symptoms, the allowed verbs and the unit list.
3. **vet** (no model): every sequence goes through the real allowlist. Refused
   ones are counted and never run. Two controls are added per case: `none` (do
   nothing; it must stay broken, so the fault is real) and `ref` (a known fix; it must
   work, so the gym is real).
4. **trial** (max 2 at once, a fresh hosted runner each): inject the case's fault,
   check the health check fails, run the vetted actions with fixed argv (never a shell,
   stop at the first failure), wait, run the health check, count newly failed units,
   clean up. The case's own health check scores it.
5. **judge** (no model): per case, every sequence with fixed-of-trials and a Wilson
   interval, the shortest model sequence that fixed it every time, and whether the case
   can be trusted (controls behaved).
6. **publish** (the only job that writes, `issues: write`): one rolling issue
   labelled `forge`.

Cases (`gym.toml`): a systemd unit in a crash loop, a timer that stopped, and a
one-shot unit left in failed state. All are on the runner itself (systemd, root);
cases built from the catalogue (`from_scenario`) reuse that scenario's inject and
repair steps. Faults that need config edits cannot be fixed by allowed actions
alone; the gym will say so by finding no sequence.

Not covered yet: KVM VM targets (slower), mounts, containers and the `dpkg_configure` and
`time_sync` cases (a case needs a health check first), and many trials per sequence
(`trials`, up to 5, and `max_trials` cap the cost; "50 out of 50" needs several runs).

Budget: at most 6 Forge jobs at once. Job A uses 4; this job uses 2 for generate and
2 for trials, Monday 04:30 Phoenix.
