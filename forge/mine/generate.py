"""Ask one pinned model to list the log messages in windows of the fetched source files. Replies only.

    python3 -m forge.mine.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf \
        --src src --windows 12 --out gen-out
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

from forge.mine import prompts as P  # noqa: E402
from forge.mine import windows as W  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--windows", type=int, default=12)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    srcs = json.loads((a.src / "sources.json").read_text(encoding="utf-8"))
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for s in srcs:
        text = (a.src / f"{s['name']}.txt").read_text(encoding="utf-8", errors="replace")
        for w in W.pick(W.windows(text), a.windows):
            jobs.append((s, w, W.numbered(text, w["start"], w["end"])))
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0, "windows": len(jobs)}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            s, w, code = jobs[i]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            sampler = dict(row["sampler"])
            sampler["temperature"] = 0.0
            try:
                text, toks = ask(srv.base, P.messages(s, code), sampler, 700, 11000 + i)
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
                s, w, _ = jobs[i]
                rows.append({"source": s["name"], "start": w["start"], "end": w["end"], "model": a.model, "raw": text})
                if stats["requests"] % 5 == 0:
                    print(f"gen: {stats['requests']}/{len(jobs)} windows, {stats['tokens']} tokens, {int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "mined.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model read no window")


if __name__ == "__main__":
    main()
