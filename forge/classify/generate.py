"""The teacher: one pinned model labels every line, twice (greedy and sampled). Labels only.

    python3 -m forge.classify.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf \
        --prep prep-in --out gen-out
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.classify import prompts as P  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402

BATCH = 20


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--prep", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    lines = [json.loads(x) for x in (a.prep / "lines.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    batches = [lines[i:i + BATCH] for i in range(0, len(lines), BATCH)]
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(b, k) for b in batches for k in range(2)]
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "bad_replies": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            batch, k = jobs[i]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            sampler = dict(row["sampler"])
            if k == 0:
                sampler["temperature"] = 0.0
            try:
                text, toks = ask(srv.base, P.messages(batch), sampler, min(row["n_predict"], 600), 6000 + i)
                return i, text, toks, None
            except Exception as exc:  # noqa: BLE001
                return i, None, 0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for i, text, toks, err in pool.map(one, range(len(jobs))):
                stats["requests"] += 1
                batch, k = jobs[i]
                if err:
                    stats["errors"] += 1
                    continue
                stats["tokens"] += toks
                labels = P.parse(text, len(batch))
                if labels is None:
                    stats["bad_replies"] += 1
                    continue
                for ln, lab in zip(batch, labels):
                    rows.append({"id": ln["id"], "ask": k, "label": lab, "model": a.model})
                print(f"gen: {stats['requests']}/{len(jobs)} requests, {stats['tokens']} tokens, "
                      f"{int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "labels.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model labelled nothing")


if __name__ == "__main__":
    main()
