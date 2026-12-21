"""Ask one pinned model for a Rust test per mutant task. Writes raw replies only.

    python3 -m forge.mutants.generate --model qwen35-4b --server llama-bin/llama-server \
        --gguf models/X.gguf --tasks tasks.jsonl --smoke smoke-src --samples 2 --out gen-out

The prompt builder is the smoke repo's (v3/realwork/prompts.py at the pinned
commit, protocol v3-kill-mutant-1). Nothing here compiles or runs a reply:
it is stored as a JSON string and judged later by forge.mutants.judge.
"""
import argparse
import json
import os
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask, fixed_seeds  # noqa: E402


def case_seed(task_id, k):
    """The sampler seed of reply k for one task: fixed per case (not per place in the list, not per round), so a
    task asked again on the same code gets the same replies and killed_rate is the same every time (FT-1327)."""
    return 7000 + 8 * (zlib.crc32(str(task_id).encode("utf-8")) % 100000) + k


def load_prompts(smoke):
    sys.path.insert(0, str(Path(smoke).resolve()))
    from v3.realwork import prompts  # noqa: E402
    return prompts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--tasks", required=True, type=Path)
    ap.add_argument("--smoke", required=True)
    ap.add_argument("--samples", type=int, default=2)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    ap.add_argument("--part", type=int, default=0, help="this leg, 0-based: it works on every parts-th task from here")
    ap.add_argument("--parts", type=int, default=1, help="how many parallel legs share the tasks")
    a = ap.parse_args(argv)
    if not (1 <= a.parts <= 8 and 0 <= a.part < a.parts):
        raise SystemExit("--parts must be 1..8 and --part 0..parts-1")
    prompts = load_prompts(a.smoke)
    row = fetch.model_row(a.model)
    recs = [json.loads(x) for x in a.tasks.read_text(encoding="utf-8").splitlines() if x.strip()]
    recs = recs[a.part::a.parts]  # the pick round-robins over files, so every leg gets a mix
    if not recs:
        print(f"gen: leg {a.part}/{a.parts} has no task")
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "candidates.jsonl").write_text("", encoding="utf-8")
        (a.out / "gen.json").write_text(json.dumps({"model": a.model, "part": a.part, "parts": a.parts, "requests": 0}), encoding="utf-8")
        return
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(r, k) for r in recs for k in range(a.samples)]
    t0 = time.monotonic()
    deadline = a.deadline_minutes * 60
    stats = {"requests": 0, "errors": 0, "tokens": 0, "skipped_deadline": 0}
    out_rows = []

    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(job):
            rec, k = job
            if time.monotonic() - t0 > deadline:
                return job, None, 0, "deadline"
            msgs = prompts.build_messages(rec)
            # sample 0 is greedy, the rest use the model's sampler (as in the smoke repo)
            sampler = dict(row["sampler"])
            if k == 0:
                sampler["temperature"] = 0.0
            try:
                text, toks = ask(srv.base, msgs, sampler, row["n_predict"], case_seed(rec["id"], k))
                return job, text, toks, None
            except Exception as exc:  # noqa: BLE001 (one failed request must not end the run)
                return job, None, 0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for job, text, toks, err in pool.map(one, jobs):
                stats["requests"] += 1
                if err == "deadline":
                    stats["skipped_deadline"] += 1
                elif err:
                    stats["errors"] += 1
                    print(f"gen: request failed: {err}", flush=True)
                else:
                    stats["tokens"] += toks
                    out_rows.append({"task": job[0]["id"], "model": a.model, "sample": f"s{job[1]}", "raw": text})
                print(f"gen: {stats['requests']}/{len(jobs)} requests, {stats['tokens']} tokens, "
                      f"{int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "candidates.jsonl", "w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info,
            "part": a.part, "parts": a.parts, "protocol": "v3-kill-mutant-1", "fixed_seeds": fixed_seeds(), **stats, "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"gen: done: {len(out_rows)} replies, {stats}")
    if not out_rows:
        raise SystemExit("the model wrote no reply")


if __name__ == "__main__":
    main()
