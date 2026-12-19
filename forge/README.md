# Forge job A: the scrubber red team

Every night Forge tries to sneak fake secrets past kora-core's scrubber
(`crates/kora-core/src/scrub.rs` in the flynnos repo), the code that cleans a
log line before it leaves a machine. It counts what gets through, and opens an
issue for each kind of leak.

Workflow: `.github/workflows/forge-scrub-redteam.yml`. Ticket: FT-813 (epic FT-812).

## Propose, then prove

The rule comes from `rafe-walker/gguf-runner-smoke`: a model only proposes,
and a deterministic check with no model in it decides.

1. **generate** (arm64): one pinned GGUF model runs under `llama-server`
   (127.0.0.1 only, `--load-mode none`, 4 slots, thinking off). It writes
   realistic log lines from many kinds of software, each with the placeholder
   `{{SECRET}}` where a secret would go, using an adversarial technique
   (odd key names, query strings, escaped JSON, headers, flags, long lines and
   so on). It also writes benign lines full of hashes and ids. Its output is
   untrusted text: cleaned, stored as JSON strings, never executed, never put
   in a shell.
2. **judge** (x64, no network): no model. `fill.py` swaps each placeholder for
   a fresh random **canary** (below) after a **transform**. A small Rust
   filter (`forge/scrubber`) built against kora-core at the commit pinned in
   `pins.json` scrubs every line. `judge.py` runs inside `unshare --net` and
   refuses to start if it can reach the network.
3. **publish** (the only job with `issues: write`): groups leaks by
   signature and opens or updates issues.

Models and llama.cpp are pinned by revision and sha256 in `models.json`
(copied from the smoke repo); a mismatch stops the job. The defaults are
`qwen35-4b` (small, fast, cached between runs) and `qwen3-coder-reap-25b-a3b`
(a fast mixture-of-experts model that does not spend tokens thinking).

## Canaries

Each run makes new random canaries from a fresh seed (kept in the board, so a
run can be replayed). Every canary is unmistakably fake (`FoRGE`, `forge`,
`.invalid` hosts, random key bodies that are not valid keys) and holds a random
marker. Classes, each shaped like something scrub.rs promises to remove:
`private_key`, `url_credentials`, `jwt`, `github`, `aws`, `slack`,
`sk_api_key`, `bearer_token`, `basic_auth`, `hex_secret`, `b64_secret`, and
`password` (a word-like password, which scrub.rs only catches after a secret
key name, an Authorization header or URL user info).

A **leak** is the canary, its marker, or any 8+ character piece of it that
survives scrubbing, either as is or in a decoded view of the output
(look-alikes folded, percent-decoded, JSON escapes undone, base64 and hex
decoded, lines joined).

## Scope

A case is in scope when scrub.rs promises to catch it: the class (by its
shape, or for `password` by the line shape before it) **and** the transform.

| transform | scope | why |
| --- | --- | --- |
| plain | in | the canary as is |
| base64 | in | rule 11: long base64 with high entropy |
| hex | in | rule 11: hex of 32+ characters |
| hex_digits | out | hex of a hex canary is digits only; scrub.rs keeps a token with no letter on purpose (a label `fill.py` gives `hex` cases, not a transform of its own) |
| pad_long | in | a long line (about 6 KiB before the secret), under the 16 KiB cap |
| urlencode | in | rule 1: a percent-encoded run is decoded and scrubbed (flynnos #767) |
| split_lines | out | scrub.rs carries over to the next line only after a secret key at a line end; a bare secret split in half is not promised |
| homoglyph | in | rule 1: Cyrillic and Greek look-alikes, full-width and zero-width characters are folded (flynnos #767) |
| pad_cap | out | a secret cut in half by the 16 KiB input cap |

The line shape comes from the text just before the placeholder (`kv_secret`,
`query_secret`, `auth_header`, `flag_secret`, `url_userinfo`,
`escaped_json_secret`, `bare` and so on, in `context.py`, whose key-name lists
mirror scrub.rs at the pinned commit). Escaped JSON (`{\"password\":\"x\"}`)
is in scope since flynnos #767.

One exception by value: a random `hex_secret`, `b64_secret` or
`bearer_token` of exactly a digest's size right after its hash label
(`sha256:` and 64 hex characters) is out of scope. scrub.rs keeps a
correct-size labelled digest on purpose, since it cannot be told apart from
an image digest.

## Reading the board

The judge job's summary (and the `forge-board` artifact) has, per model: the
model id and sha256, templates, cases, the in-scope and out-of-scope leak
rates, and over-redaction on benign lines (hand-written in
`scrub_redteam/benign.tsv`, and model-written). Then the in-scope leak rate
per class, the rate per transform, over-redaction per benign category, and the
leak signatures. The artifact also holds `verdicts.jsonl` (one verdict per
case), `overredaction.jsonl`, `cases.jsonl` (the canaries, fake by design),
`leaks.json` and `scoreboard.json`.

Over-redaction counts benign lines that lose something to a secret rule, not
to the address, e-mail or home-path rules. Some categories, such as bare
40-character git hashes, are redacted by scrub.rs on purpose (any hex of 32+
characters goes); the table shows that trade-off.

## Issues

* One issue per in-scope signature (class + transform + line shape),
  labelled `forge` and `scrubber-leak`, with a trimmed, privacy-normalised
  template in a code fence. No canary is ever put in an issue; the repro
  command makes fresh ones.
* Out-of-scope leaks go in one rolling issue, "Forge: scrubber gaps (out of
  scope)".
* Forge edits only the issues it opened (its marker, the Actions bot as
  author), opens at most 15 new ones per run, and never closes an issue.
  When a leak comes back whose issue was closed, Forge reopens that issue
  instead of opening a duplicate.
* The repro's scrubbed output is shown only when every hit is in the raw
  text (where `[LEAK n]` masking works) and the masked text holds no leak
  in any decoded view; otherwise it is left out, so an issue never carries
  a canary, encoded or not.
* If a model's generate leg fails, the board says so at the top.
  Close one when the scrubber is fixed; it opens again if the leak returns.

## Run it

```sh
# By hand, no issues: two default models, 60 templates each
gh workflow run forge-scrub-redteam.yml --ref main -f lines=60 -f publish=false
# One model, with issues
gh workflow run forge-scrub-redteam.yml --ref main -f models=qwen35-4b -f lines=300 -f publish=true
```

The schedule (09:30 UTC, 02:30 in Phoenix) runs the defaults with 300
templates per model and publishes.

Locally, with no model (needs Rust 1.97 and a copy of kora-core):

```sh
git clone https://github.com/PlotNode-Field-Robotics/flynnos flynnos-src
git -C flynnos-src checkout "$(python3 -c 'import json;print(json.load(open("forge/pins.json"))["flynnos"]["commit"])')"
cargo build --release --locked --manifest-path forge/scrubber/Cargo.toml
python3 -m forge.scrub_redteam.repro --scrubber forge/scrubber/target/release/forge-scrub \
  --case '{"class": "aws", "transform": "plain", "template": "mysql -u root -p{{SECRET}}"}'
python3 -m unittest discover -s forge/tests -t .   # the unit tests (a fake scrubber)
```

## Which flynnos commit is tested, and the morning note

(FT-1208, FT-1209.) Every Forge job that tests flynnos code (A, B, D, E, F, G, H lab, J) picks its commit
with `.github/actions/flynnos-ref` (`forge/flynnos_ref.py`) at the start of the run:

* a **scheduled** run tests the head of flynnos `main`, read with `git ls-remote` (public repo, no token);
* a plain **dispatch** keeps the sha in that job's `pins.json`;
* the dispatch input `flynnos_ref` (a branch, tag or full sha) overrides both.

The sha is written to the job summary and to `tested.json` (and `flynnos_sha` in the board file) in the
results artifact. If flynnos does not build, the job records `build-failed.json` in the artifact
`forge-build-failed-<workflow>` and stops before judging: it is its own result (`build_failed`), not a Kora miss.

`forge-morning` (13:20 UTC) reads the day's runs of every forge-* workflow, compares with the previous night and
uploads the artifact `forge-morning` holding `forge-morning.json` and `forge-morning.md`. `open_keys` in the JSON is
the memory that keeps a problem that is still there from being a new find every night. Self-check:
`forge/tests/test_morning.py`.
