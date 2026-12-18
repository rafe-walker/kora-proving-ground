"""Ask one pinned model for playbook drafts. Raw replies only; a draft is just text.

    python3 -m forge.draft.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf \
        --prep prep-in --drafts 2 --out gen-out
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

from forge.draft import prompts as P  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--prep", required=True, type=Path)
    ap.add_argument("--drafts", type=int, default=2)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    targets = json.loads((a.prep / "targets.json").read_text(encoding="utf-8"))
    info = json.loads((a.prep / "info.json").read_text(encoding="utf-8"))
    example = (a.prep / "example.toml").read_text(encoding="utf-8")
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(t, k) for t in targets for k in range(a.drafts)]
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    rows = []
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def one(i):
            scn, k = jobs[i]
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return i, None, 0, "deadline"
            sampler = dict(row["sampler"])
            if k == 0:
                sampler["temperature"] = 0.0
            try:
                text, toks = ask(srv.base, P.messages(scn, example, info["verbs"], info["checks"]), sampler,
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
                    rows.append({"sid": jobs[i][0]["sid"], "model": a.model, "ask": jobs[i][1], "raw": text})
                print(f"gen: {stats['requests']}/{len(jobs)} requests, {stats['tokens']} tokens, "
                      f"{int(time.monotonic() - t0)} s", flush=True)
        sinfo = srv.info
    with open(a.out / "drafts.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "server": sinfo, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the model wrote no reply")


if __name__ == "__main__":
    main()
