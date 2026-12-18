# Forge job J: parser and scrubber-rule builder

Workflow: `.github/workflows/forge-rule-builder.yml`. Ticket: FT-1143 (epic FT-812).

Each new app Flynn adds needs a log parser, and sometimes a scrubber rule. Small models
write the regexes; a plain program proves them.

- `specs.toml` lists what to build, with synthetic labelled lines: three parsers (a KVM
  daemon, a VPN client, a media manager) and three scrubber rules (hyphenated
  passphrase, numeric PIN, quoted Wi-Fi key).
- **build** compiles `forge/rules/filter` against kora-core at the pinned flynnos commit and
  self-checks it. It runs matches on the `regex` crate that kora-core's scrubber uses.
- **generate** (arm64, max 2 at once): a pinned model proposes `{"pattern", "replacement"}` per spec.
- **judge** (no secrets, no model). A parser is accepted when it compiles within a 2 MiB size
  limit, matches every labelled example with exactly the wanted group values, matches no line of
  another format, and survives a timing fuzz (64 KiB lines of repeats, near-matches, long runs;
  250 ms budget). A scrubber rule is applied after kora-core's scrubber and is accepted when it
  hides the secret in every example without cutting the line in half, changes none of the spec's
  benign lines and none of job A's clean corpus (`scrub_redteam/benign.tsv`), and passes the same fuzz.
  Shortest accepted pattern wins per spec. The board notes examples the scrubber already hid.
- **publish** (the only job that writes): with `FORGE_FLYNNOS_TOKEN`, a DRAFT PR to flynnos adding
  `docs/forge/rules/{rules.toml,board.md}`; without it, one issue here. Never merged by itself, and
  nothing is wired into kora-core.

The regex crate matches in linear time, so catastrophic backtracking cannot happen there; the fuzz
still rejects patterns that build huge automata or are slow in practice, and keeps the check honest
if a rule is ever used on another engine. Budget: 2 jobs for generate, Saturday 04:30 Phoenix.
