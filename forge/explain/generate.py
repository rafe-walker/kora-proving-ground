"""Ask one pinned model to explain each incident. Replies only.

    python3 -m forge.explain.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf --prompts prep-out/prompts.json --asks 2 --out gen-out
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

from forge.explain import incidents as I  # noqa: E402
from forge.explain import prompts as P  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--prompts", required=True, type=Path, help="prompts.json from prep: Kora's own prompts")
    ap.add_argument("--asks", type=int, default=2)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    incs = I.load()
    prompts = {p["incident"]: p for p in json.loads(a.prompts.read_text(encoding="utf-8"))}
    missing = [i["id"] for i in incs if i["id"] not in prompts]
    if missing:
        raise SystemExit(f"no prompt for {missing}")
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(i, k) for i in incs for k in range(a.asks)]
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(n):
            inc, k = jobs[n]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return n, None, 0, 0.0, "deadline"
            sampler = dict(row["sampler"])
            sampler["temperature"] = 0.0 if k == 0 else 0.5
            t = time.monotonic()
            try:
                text, toks = ask(srv.base, P.messages(prompts[inc["id"]]), sampler, 220, 12000 + n)
                return n, text, toks, time.monotonic() - t, None
            except Exception as exc:  # noqa: BLE001
                return n, None, 0, 0.0, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for n, text, toks, secs, err in pool.map(one, range(len(jobs))):
                stats["requests"] += 1
                if err:
                    stats["errors"] += 1
                    continue
                stats["tokens"] += toks
                inc, k = jobs[n]
                rows.append({"incident": inc["id"], "ask": k, "model": a.model, "tokens": toks, "seconds": round(secs, 2), "raw": text})
        info = srv.info
    with open(a.out / "explanations.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model explained nothing")


if __name__ == "__main__":
    main()
