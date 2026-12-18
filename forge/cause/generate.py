"""Ask one pinned model for the root cause of each cascade. Replies only.

    python3 -m forge.cause.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf --asks 3 --out gen-out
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

from forge.cause import cascades as C  # noqa: E402
from forge.cause import prompts as P  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--asks", type=int, default=3)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    cascades = C.load()
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(c, k) for c in cascades for k in range(a.asks)]
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            c, k = jobs[i]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            sampler = dict(row["sampler"])
            if k == 0:
                sampler["temperature"] = 0.0
            try:
                text, toks = ask(srv.base, P.messages(c), sampler, 80, 10000 + i)
                return i, text, toks, None
            except Exception as exc:  # noqa: BLE001
                return i, None, 0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for i, text, toks, err in pool.map(one, range(len(jobs))):
                stats["requests"] += 1
                if err:
                    stats["errors"] += 1
                    continue
                stats["tokens"] += toks
                c, k = jobs[i]
                rows.append({"cascade": c["id"], "ask": k, "model": a.model, "raw": text})
                if stats["requests"] % 10 == 0:
                    print(f"gen: {stats['requests']}/{len(jobs)} requests, {stats['tokens']} tokens, {int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "picks.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model picked nothing")


if __name__ == "__main__":
    main()
