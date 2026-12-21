# Forge job B: mutant killers for kora-core and tentacle-act

Workflow: `.github/workflows/forge-mutant-killers.yml`. Ticket: FT-1137 (epic FT-812).

cargo-mutants plants small bugs ("mutants") in the safety code. Some survive
the current tests. Forge asks small free models for a test that would catch
each survivor, and a program with no model in it decides.

1. **mutants** (x64, N parallel shards, default 24, about 12 minutes each):
   cargo-mutants 27.1.0 on the target files of flynnos at the commit tested,
   each shard `--shard k/N --sharding round-robin`. A shard stops itself at a
   time cap (75 minutes of cargo-mutants, input `cap_minutes`) and always
   uploads what it finished with `partial: true`, so a slow night is never
   lost. Inputs: `shards` picks N; `shard` (K/N) runs one slice only.
   **merge** (`forge/mutants/merge.py`) joins the shards into one `mutants.out`
   (mutants keyed by content, duplicates kept once, a survivor wins a
   disagreement) and reports tested, caught, missed, timeouts, unviable and the
   shards partial or failed. A shard whose baseline fails (exit 4) makes the run
   `build_failed`, unless the baseline only timed out (`baseline.py` reads the
   log): that shard is run again with a 300 s limit, and if it times out again it
   fails as `baseline_timeout`, which is a Forge problem and never `build_failed`. The smoke repo's `extract_tasks.py` (checked out at its
   pinned commit, not copied) turns each survivor into a task record;
   `pick.py` keeps the fair ones (pure code, short function, one per line) and
   spreads them over the files.
2. **generate** (arm64, max 2 at once): a pinned model writes one `#[test]` per
   task with the smoke repo's `v3-kill-mutant-1` prompt. Replies are stored as
   JSON strings only.
3. **judge** (x64, no secrets, **no network**): `mutscan` extracts and scans the
   test, then the smoke repo's `accept.py` checks that it compiles, passes on the
   real code 5 times, keeps the crate's suite green, and **fails on the mutant
   after going through the mutated function**. Accepted tests are written into a
   copy of the code as `killers.patch`, and the patched crate suites must pass
   once more. The board (`board.md`, per-model accepted rate with a Wilson
   interval, one row per mutant) is the job summary and the `forge-board-mutants`
   artifact.
4. **publish** (the only job that writes): a **draft** pull request to flynnos
   labelled `forge` with the patch; auto-merge is never turned on. It needs the
   secret `FORGE_FLYNNOS_TOKEN` (a fine-grained token for the flynnos repo that
   Flynn creates). Without it, one issue here labelled `forge` carries the board
   and the patch instead.

**Fixed seeds (FT-1327).** The mutants (cargo-mutants is deterministic, finished shards are cached) and the
picks (`pick.py`) are the same for one flynnos sha, so the only thing that could move `killed_rate` was the
model's sampling. Replies now use a fixed seed per task (`case_seed`: the task id, not its place in the list
and not the round), the llama.cpp slot starts cold (`cache_prompt: false`), and the job runs once per sha
(`fixed` in `forge/round.py`). `board.json` carries `fixed_seeds` and `task_set` (a fingerprint of the picked
mutants). A hand run with `explore` asks with fresh seeds to look for new killing tests; the digest does not
compare such a run with fixed-seed rounds. Cost: one sha, one draw of the model, so new killing tests appear
when the sha (or the pick) changes, not on every round.

Targets (`pins.json`): `scrub`, `drain`, `planner`, `order_gate` (wire.rs,
allow.rs) and `signature` (verify.rs, nonce.rs). The `tentacle` crate itself is
not a target yet (Linux-only collectors need the machine).

Runner budget: Forge takes at most 6 jobs at once. Job A uses 4 generate
slots at 02:30 Phoenix; job B runs Tuesday and Friday at 04:30 Phoenix with up to 8
mutants shards, then 4 generate legs (every 4th task each), then the judge.

Caveat: the judge runs model-written Rust in the runner with no network and no
token on disk (checkouts keep no credentials). `mutscan` and `accept.py` also
scan the test for file, process, clock and unsafe use, but they are filters, not
the boundary.

Run once by hand: Actions, forge-mutant-killers, Run workflow, with
`targets=signature`, `count=4`, `samples=2`.
