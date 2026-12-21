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

* a **scheduled** run (before the rounds below, every job was scheduled) tests the head of flynnos `main`, read with `git ls-remote` (public repo, no token);
* a plain **dispatch** keeps the sha in that job's `pins.json`;
* the dispatch input `flynnos_ref` (a branch, tag or full sha) overrides both.

The sha is written to the job summary and to `tested.json` (and `flynnos_sha` in the board file) in the
results artifact. If flynnos does not build, the job records `build-failed.json` in the artifact
`forge-build-failed-<workflow>` and stops before judging: it is its own result (`build_failed`), not a Kora miss.

The morning note was replaced by the digest of every round (below). `forge/morning.py` keeps the extractors
that decide what a find is; `forge/tests/test_morning.py` checks them.

## Rounds, around the clock (FT-1254)

Forge no longer runs once a night on cron. `forge-round` runs a **round** (`forge/round.py`): it reads the head
of flynnos `main` (public, no token), dispatches every Forge job at that one sha with a round id
(`rYYYYMMDDHHMM-<sha7>`) and a fresh round seed, waits for them, writes `round.json`, writes the digest, and
starts the next round. About 14 rounds a day if a round takes about 100 minutes; about 30 to 40 if the mutant
shards are cached. The jobs have no cron of their own any more; a hand dispatch of one still works, with the
inputs it always had.

* **Back to back.** Three jobs in `forge-round.yml`: `round` (dispatch and wait), `digest`, `next` (dispatch the
  next round). The concurrency group `forge-round` allows one running round and one waiting; `next` also refuses
  to dispatch while another round is queued or running, so there is never a double. Between rounds there is a
  gap of at least 10 minutes. After rounds in which every job failed the gap grows: 10, 20, 40 minutes, and
  3 hours from the third failed round in a row, which the digest also files as a find
  (`forge-round:job_failing:rounds`).
* **No new secret.** Dispatching uses the job's own `GITHUB_TOKEN` with `actions: write`. A `workflow_dispatch`
  made with the default token does start a run (the one event GitHub allows it), so there is no PAT and no app
  secret, and `workflow_run` chaining is not used. Publishing a draft PR to flynnos still uses
  `FORGE_FLYNNOS_TOKEN` as before, in each job's own publish step.
* **Kill switch.** Set the repository variable `FORGE_CONTINUOUS` to `off` (Settings, Secrets and variables,
  Actions, Variables). GitHub fixes a run's `vars` when the run is created, not when a job starts, so the
  running round and its `next` job do not see the change, and that `next` still dispatches one more round.
  The new round is created after the switch and sees `off`: a `chain` or `backstop` round that sees `off`
  skips its work at once, writes a "skipped: kill switch" note, and its `next` job does not dispatch. A round
  already queued when the switch flips can still run in full, so the worst case is one full extra round plus
  one skip. Cancelling a running `forge-round` run also stops the chain. To resume the chain you must delete
  the variable (or set it to anything but `off`) and run `forge-round` by hand (Actions, forge-round, Run
  workflow). A hand run while the variable is `off` runs one round only and then stops; its summary says so.
* **Backstop.** `forge-round-backstop` runs hourly on cron (GitHub may run it hours late; nothing depends on it).
  It starts a round only if none has started in the last 3 hours and none is waiting, and never while the switch
  is `off`.
* **A round on every flynnos merge.** There is no hook in flynnos: each round reads the public head of flynnos
  `main` when it starts, so the round after a merge tests the merge. If `main` moves while a round runs, that
  round starts no more jobs (the ones running finish, the rest are recorded `skipped_stale`) and the next round,
  which starts at once, tests the new sha, so a merge does not wait for a long round. A round whose sha differs
  from the previous round's is tagged `trigger: merge` in `round.json`.
* **Concurrency.** The free plan allows 20 jobs at once for the account. The dispatcher keeps the weights of the
  running Forge jobs (their widest parallel stage) at 18 or less; its own job is 1; that leaves 1 spare. A job
  counts as its weight, or as fewer when fewer of its jobs are really queued or running (it asks GitHub for the
  run's jobs on every poll; an error counts as the full weight), so the slots a finished shard stage no longer
  uses start the next job. Heaviest first: mutant-killers 12, scrub-redteam 4, the rest 2 each.
* **Fair use.** This is ordinary testing of our own software on free runners of a public repo: no mining, no
  serving of traffic.

### Random jobs and fixed jobs

Every Forge model call used a fixed sampler seed per request, so a re-run asked the model the same thing. Each
round now gets a fresh seed (`round_seed` in `round.json`, `round_seed` and `round_id` in each job's
`tested.json`), and `forge.scrub_redteam.generate.ask` adds it to every request's seed (`FORGE_ROUND_SEED`).
At temperature 0 the seed changes nothing, which is why those jobs are fixed.

| job | kind | why |
| --- | --- | --- |
| scrub-redteam | random every round | fresh canaries and sampled templates |
| dialect-fuzz | random every round | sampled rewrites |
| explain-lab | random every round | replies after the first are sampled at temperature 0.5 |
| injection-shield | random every round | sampled attacks, random canary tokens |
| playbook-drafter | random every round | sampled playbooks |
| repair-gym | random every round | sampled repair sequences |
| rule-builder | random every round | sampled regexes |
| scenario-factory | random every round | sampled scenarios |
| mutant-killers | fixed (FT-1327) | the survivors of a given sha are always the same (cached, below) and the tests written for them use a fixed seed per case, so killed_rate is the same every time; a hand run with `explore` asks with fresh seeds |
| root-cause | fixed | temperature 0 on fixed synthetic cascades: the same answer every run |
| source-mining | fixed | temperature 0 on pinned source files: the same answer every run |
| tiny-classifier | fixed | temperature 0 labels on fixed truth lines |

A fixed job runs once per **key**: the flynnos sha it tests plus the kp commit (just the kp commit for the two
that test no flynnos code). The key is in the run name (`forge-root-cause [round] [key K]`), and the dispatcher
skips the job when a successful run with that key exists (`skipped_fixed` in `round.json`). A new flynnos merge
or a new kp commit makes a new key.

### Shorter rounds

* **mutant-killers runs 24 shards** (FT-1290; was 16 and 8 before), at most 12 at a time (two even waves of
  about 14 minutes), each capped at 35 minutes of cargo-mutants (partial work is still kept). A finished shard
  is saved in the Actions cache under a key made from the **content of the crates under test** (their source,
  tests and manifests, the workspace crates they depend on by path, the workspace manifest and lockfile; see
  `forge/mutants/treekey.py`), the files, packages, cargo-mutants version, toolchain, cap and the shard layout.
  Flynnos main moves many times a day in crates this job never reads; those rounds restore every shard and skip
  the toolchain and cargo-mutants (about 30 minutes saved). A partial shard is never saved.
* **The model work is cut into parallel legs.** mutant-killers writes its replies in 4 legs (every 4th task each)
  instead of one 38-minute job; scrub-redteam cuts the big model into 3 legs of 100 templates (about 22 minutes
  instead of 64) and keeps the small one whole. The counts and the cases are the same as before: the legs'
  templates and replies are joined before judging (`forge-gen-<model>-<leg>`, `forge-mut-gen-<model>-<leg>`).
* GGUF models and llama.cpp are cached by sha256 (`actions/cache`, as before; the 25B model is 11 GiB, over
  the repository's cache budget, so each of its legs downloads it, about a minute); Rust is cached by
  `Swatinem/rust-cache` keyed on the code under test.
* **Storage.** Intermediate artifacts are kept 3 days, results boards 7 days, per-round files (`forge-round`,
  `forge-digest`) 7 days, and the daily summary (`forge-daily`) 30 days.

### The digest (replaces the morning note)

The `digest` job of every round (`forge/digest.py`) covers all rounds since the last digest (a digest that
failed once is made up by the next). It reads each job's results with the extractors in `forge/morning.py` and
keeps a 24-hour ring of rounds in `forge-digest-state.json`. The artifact `forge-digest` holds:

* `forge-digest.json` (version 2, read by the importer on ARCADE): every find of the last 24 hours, deduplicated
  by key across rounds, each with `count` and `of` ("seen in 9 of 14 rounds"; `of` is the rounds in which its job
  ran), `first_round`, `last_round` and `flaky` (seen in one round only while its job ran in 4 or more rounds after it first showed up; a brand-new find is never flaky). Also
  `open_keys`, `gone`, and `stats`: rounds today, rounds in the window, median round minutes, jobs that failed or
  timed out in the latest round.
* a job that fails or times out in **3 rounds in a row** becomes a find of kind `job_failing` (key
  `<job>:job_failing:streak`), so the importer files a ticket; one failed run is only shown in `stats`.
* `forge-digest.md` (this round) and `forge-daily.md` (trends across the day's rounds: headline score per job
  per round, new finds, finds gone), which the importer posts as the single status update of the day.

Self-checks: `forge/tests/test_round.py`, `forge/tests/test_digest.py`, `forge/tests/test_stability.py`.

### Scores are counts with an interval (FT-1327)

A round draws its trials once, with a fresh seed, so a bare rate moves by chance (on one flynnos sha, with
the code unchanged, over 6 rounds the headline moved, as range and standard deviation in points: dialect-fuzz 9
and 3.7, playbook-drafter 17 and 7.2, rule-builder 17 and 9.1, repair-gym 67 and 25, mutant killed_rate 6 and 2.6). Forge now says how sure each number is and judges changes
with that, not with the last round:

* **Every headline rate has its counts and a 95% Wilson interval** (`forge/stats.py`): `k` of `n` in the job's
  score (`hit`/`scored`, `killed`/`tasks`, `accepted`/`tried`, `trials_fixed`/`trials`, `proposals_ok`/`proposals`,
  `pass`/`n`, `correct`/`n`, and so on; the map is `COUNTS` in `forge/morning.py`), and `rate`, `ci_lo`, `ci_hi`,
  `ci_n` beside it in `forge-digest.json`, `forge-digest.md` and each job's own board.
* **More trials where a trial is cheap.** repair-gym is scored per trial (the model's sequences run on fresh VMs,
  refused ones count as failed), not per case (3 cases: 0, 1/3, 2/3 or 1); its trial cap is 24 and the cases take
  turns under it (before, the first case used the whole cap and one case was never run). rule-builder asks 8
  proposals per spec (was 3) and scores per proposal (48), not per spec (6). playbook-drafter asks 4 drafts per
  target (was 2: 48 trials, not 24).
* **A regression is a drop clearly below a rolling baseline.** The baseline pools the 6 rounds before the first
  round on the sha under test (`BASELINE_ROUNDS`); the new side pools the sha's own last 6 rounds. Only when the
  two 95% intervals do not overlap is it a find of kind `regression` (key `<job>:regression:<metric>`), and only
  for the jobs that were already judged for regression. One lower round against the one before it is never one.
  Each job in `forge-digest.json` has `baseline` and `verdict` (`worse`, `better`, `same`, `new`).
* **Flaky means more movement than the interval allows.** On one sha, a metric that moves both ways *and* has two
  rounds whose intervals do not overlap is a `flaky_metric` find. Wobbling inside its interval is not.
* **mutant-killers is deterministic** for one sha and one mutant set. Measured over 6 rounds on one sha: the
  1559 mutants, the 61 survivors and the 16 picked were identical every round, no shard was partial, failed or
  cached differently, and the picked set had one fingerprint. The only thing that moved was the model's
  sampling: replies 1 to 3 of each task used the round's fresh seed, and 0 to 1 of 64 replies passed. So the cause
  was the seed, not timeouts, sharding or the cache. Replies now use a fixed seed per task (`case_seed` in
  `forge/mutants/generate.py`, `FORGE_FIXED_SEEDS=1`, no prompt cache), the job runs once per sha like the other
  fixed jobs, and the board names the picked set (`task_set`). If two runs on one sha and kp commit still differ,
  that is a `flaky_metric` find at once (any difference, not only a separated one): look at the merge summary
  (partial or failed shards, timeouts) and at `task_set` first.
