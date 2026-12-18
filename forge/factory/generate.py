"""Ask one pinned model for new scenario files. Writes raw replies only.

    python3 -m forge.factory.generate --model qwen35-4b --server llama-bin/llama-server \
        --gguf models/X.gguf --count 8 --out gen-out
"""
import argparse
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.factory import prompts as P  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--count", type=int, default=8)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    if not 1 <= a.count <= 64:
        raise SystemExit("--count must be 1..64")
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    topics = P.pick_topics(a.count, random.Random())
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            try:
                text, toks = ask(srv.base, P.messages(topics[i]), row["sampler"], max(row["n_predict"], 1200), 9000 + i)
                return i, text, toks, None
            except Exception as exc:  # noqa: BLE001 (one failed request must not end the run)
                return i, None, 0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for i, text, toks, err in pool.map(one, range(a.count)):
                stats["requests"] += 1
                if err:
                    stats["errors"] += 1
                    print(f"gen: request {i} failed: {err}", flush=True)
                else:
                    stats["tokens"] += toks
                    rows.append({"id": f"{a.model}.p{i}", "model": a.model, "topic": topics[i], "raw": text})
                print(f"gen: {stats['requests']}/{a.count} requests, {stats['tokens']} tokens, "
                      f"{int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "proposals.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model wrote no reply")


if __name__ == "__main__":
    main()
