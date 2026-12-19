# Forge job C: the scenario factory

Workflow: `.github/workflows/forge-scenario-factory.yml`. Ticket: FT-1138 (epic FT-812).

The catalogue has 190 scenarios. Models write more of them, on topics the
catalogue covers thinly (printers, Bluetooth-style resets, DNS oddities,
time zones, a degraded pool, full tmpfs, expired certificates and so on). The
harness decides, not a model.

1. **generate** (arm64, max 2 at once): a pinned model gets three existing
   Alpine scenarios, a topic and the rules, and writes one TOML file.
2. **static** (no model, nothing run): the catalogue's own `scenario.py check`, plus
   Forge's rules: target `container-alpine` only, id `fg-...` and unused, no
   network, mount, host-reach or kill-init tools in the steps, a template hint of
   at least 8 characters from the syslog, a playbook the catalogue already knows
   (or `none`), no `[setup]`.
3. **run**: each survivor (at most `max_run`, 2 at a time) runs through the real
   `harness/run-scenario.sh` in a fresh Alpine system container with OpenRC,
   under `permissions: contents: read` and no secrets.
4. **verdict** (no model): the bundle must show status `ok`, the three phase
   times, **every expected line in the matching log**, and a scrub
   (`extra/scrub.json`). Only then is the scenario accepted.
   A scenario whose own inject or repair step fails (`inject_failed`,
   `repair_failed`, FT-1173) is rejected here, not a red run: `forge.factory.gate`
   lets the run step pass for those two statuses only, and the verdict lists every
   rejected scenario with its kind and reason in the job summary and
   `rejected.json` (artifact `rejected`). Any other harness failure (setup,
   collect, scrub, time limit) still fails the run. Rejected scenarios are never
   promoted.
5. **publish** (the only job that writes): a **draft** PR labelled `forge` adding
   the accepted `scenarios/fg-*.toml`; an issue with the files if Actions may not
   open PRs. Never merged by Forge.

Limits of this first version: only the container target (a throwaway system
container, not yet a KVM VM); no check yet that the repair left the container
clean beyond the harness finishing; `fg-` scenarios are reviewed by a person
before they join the catalogue.

Budget: at most 6 Forge jobs at once. Job A uses 4; this job uses 2 for generate
and 2 for the harness runs, Wednesday and Saturday at 04:30 Phoenix.
