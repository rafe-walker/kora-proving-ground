# Forge job E: the playbook drafter

Workflow: `.github/workflows/forge-playbook-drafter.yml`. Ticket: FT-1141 (epic FT-812).

When a Proving Ground scenario expects a playbook that Kora's starter pack does not
catch, a small model drafts one. Kora's own code decides whether the draft is any good.

1. **prep**: builds `forge/draft/filter` (a stdin filter over kora-core's playbook loader
   and matcher, at the flynnos commit in `pins.json`), proves it takes a good draft and
   refuses one with a verb that is not allowed, replays the starter pack over the corpus
   and lists the scenarios nobody catches.
2. **generate** (arm64, max 2 at once): the model writes TOML for each target.
3. **judge** (no secrets, no model): kora-core must load the draft, which checks every
   action against the allowlist and every confirm check against the list. It must be a
   new id, `mode = "warn"`, match at least one line of its own scenario, and match **no**
   line of any other scenario or noise scenario. Best draft per target wins.
4. **publish** (the only job that writes): with the `FORGE_FLYNNOS_TOKEN` secret, a DRAFT
   PR to flynnos adding the files under `docs/forge/playbook-drafts/` (not wired into the
   starter pack), labelled `forge`; without it, one issue here with the drafts and
   evidence. Auto-merge is never turned on.

Corpus: the `expected.detection` template hints of the 190 scenarios (343 lines). They
are message fragments, so this is a screen. Replaying real captured bundles is the next
step and needs the bundle artifacts. Budget: 2 jobs for generate, Thursday 04:30 Phoenix.
