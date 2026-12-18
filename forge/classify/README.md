# Forge job G: a teacher and a tiny classifier

Workflow: `.github/workflows/forge-tiny-classifier.yml`. Ticket: FT-1142 (epic FT-812).

Running an LLM on every device is heavy, so the big model teaches a small one.

1. **prep**: the detection lines of the 190 Proving Ground scenarios, each with a truth
   label (its category, or `noise` when the scenario expects no playbook), a stable 70/30
   train/test split by hash, plus unlabelled fault lines from kora-core's own tests.
2. **generate** (arm64, max 2 at once): a pinned model labels every line twice (greedy and sampled).
3. **judge** (no secrets, no model): keeps a label only if both asks agree; a class counts
   as reliable only if its precision on truth lines is at least 0.7; on a train line the label
   must also equal the truth. That is the lesson. `forge/classify/tinyclass` (pure Rust, std
   only, no AI library, tests run in the job) learns it and is scored on the held-out truth
   lines, against always guessing the commonest class and against the teacher. Accepted only
   when the interval floor beats that baseline.
4. **publish** (the only job that writes): with `FORGE_FLYNNOS_TOKEN`, a DRAFT PR to flynnos adding
   `docs/forge/classifier/{model.tsv,board.md}`; without it, one issue here. Never merged by itself.
   Nothing is shipped inside Tentacle by Forge.

Honest limits: the lines are scenario hint fragments, and the held-out check uses the
same scenarios' truth labels, so it shows the classifier generalises to unseen lines of the
lab, not to new software. Real device lines never enter (RL-49). Thursday-free slot: Friday 04:30 Phoenix, 2 jobs.
