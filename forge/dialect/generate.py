"""Ask one pinned model for rewrites of each known fault line. Raw replies only.

    python3 -m forge.dialect.generate --model qwen35-4b --server llama-bin/llama-server \
        --gguf models/X.gguf --seeds kept.jsonl --rewrites 8 --out gen-out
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

from forge.dialect import rewrite as RW  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402

PINS = Path(__file__).resolve().parent / "pins.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--seeds", required=True, type=Path)
    ap.add_argument("--rewrites", type=int, default=8)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=80)
    a = ap.parse_args(argv)
    styles = json.loads(PINS.read_text(encoding="utf-8"))["styles"]
    row = fetch.model_row(a.model)
    seeds = [json.loads(x) for x in a.seeds.read_text(encoding="utf-8").splitlines() if x.strip()]
    a.out.mkdir(parents=True, exist_ok=True)
    per_style = max(2, a.rewrites // len(styles))
    jobs = [(s, si) for s in seeds for si in range(len(styles)) if si * per_style < a.rewrites]
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            seed, si = jobs[i]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            try:
                text, toks = ask(srv.base, RW.messages(seed, styles[si], per_style), row["sampler"],
                                 row["n_predict"], 5000 + i)
                return i, text, toks, None
            except Exception as exc:  # noqa: BLE001 (one failed request must not end the run)
                return i, None, 0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for i, text, toks, err in pool.map(one, range(len(jobs))):
                stats["requests"] += 1
                if err:
                    stats["errors"] += 1
                else:
                    stats["tokens"] += toks
                    rows.append({"playbook": jobs[i][0]["playbook"], "style": jobs[i][1], "model": a.model, "raw": text})
                print(f"gen: {stats['requests']}/{len(jobs)} requests, {stats['tokens']} tokens, "
                      f"{int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "rewrites.jsonl", "w", encoding="utf-8") as f:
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
