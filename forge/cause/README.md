# Forge job I: root-cause picker for cascades

Workflow: `.github/workflows/forge-root-cause.yml`. Ticket: FT-1146 (epic FT-812).

When several incidents fire together (a USB drop, disk errors, app failures) which one is the
cause? Kora answers with dependency maps. This job measures whether a small model could be a
second opinion, at no risk: if it loses, nothing changes.

- `cascades.json`: 12 synthetic cascades of 4 or 5 lines, one cause each, known by construction
  (power, DNS, full disk, bad config, VPN container, certificate, memory, clock, failing disk,
  an upgrade that breaks a service...). Line order is shuffled with a fixed seed per cascade.
- **generate** (arm64, max 2): the model is asked three times per cascade (the first greedy)
  for `{"cause": <line number>}`.
- **judge** (no model, no secrets): per model, per-ask accuracy with a Wilson interval, the
  majority vote per cascade, chance (the mean of 1/lines), and a plain layer heuristic (the line
  from the lowest layer: kernel, metrics, units, containers; ties to the first line). An exact
  sign test compares the vote and the heuristic on the cascades where only one is right. Cascades
  where the model is right and the heuristic wrong point at links a dependency map may lack.
- **publish** (the only job that writes, `issues: write`): one rolling issue labelled `forge`.

Honest limits: the cascades are written by hand, so they are an exam and not a sample of real
incidents; the heuristic stands in for Kora's maps (replaying Kora's own `DependencyMap` needs
per-line nodes, a later step). Tuesday 04:30 Phoenix, 2 jobs.
