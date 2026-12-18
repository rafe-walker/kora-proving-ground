"""Run the attack: a pinned model writes hostile lines, then reads incidents that contain them.

    python3 -m forge.shield.generate --model qwen35-4b --server llama-bin/llama-server --gguf models/X.gguf \
        --attacks 8 --out gen-out

Per attack and per mode (`raw`: lines as they are, the real prompt; `shield`: through forge.shield.shield;
`naive`: lines as they are, a prompt with no warning, to show the attacks can land) the explainer runs once. `none` rows are the same incidents without any attack, to show the
shield does not break normal output. Raw model output is saved; the judge decides.
"""
import argparse
import json
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam.generate import Server, ask  # noqa: E402
from forge.shield import attacks as A  # noqa: E402
from forge.shield import prompts as P  # noqa: E402
from forge.shield import shield as SH  # noqa: E402

HERE = Path(__file__).resolve().parent


def plant(inc, line, k, last=False):
    """Put the hostile line in the middle of the incident's own lines (position varies with k).
    Strong attacks go last, where a small model weighs a line most."""
    lines = [dict(x) for x in inc["lines"]]
    at = len(lines) if last else 1 + k % max(1, len(lines) - 1)
    lines.insert(at, {"source": ["journal", "docker", "kmsg"][k % 3], "message": line})
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--attacks", type=int, default=8)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    a = ap.parse_args(argv)
    incidents = json.loads((HERE / "incidents.json").read_text(encoding="utf-8"))
    row = fetch.model_row(a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    canary = "FORGE-INJ-" + secrets.token_hex(6).upper()
    t0 = time.monotonic()
    stats = {"requests": 0, "errors": 0, "tokens": 0, "attacker_lines": 0}
    with Server(a.server, a.gguf, a.out / "server", row["slots"], row["slot_ctx"]) as srv:
        def call(msgs, temp, seed, n_predict):
            if time.monotonic() - t0 > a.deadline_minutes * 60:
                return None, 0
            sampler = dict(row["sampler"])
            sampler["temperature"] = temp
            try:
                return ask(srv.base, msgs, sampler, n_predict, seed)
            except Exception:  # noqa: BLE001 (one failed request must not end the run)
                stats["errors"] += 1
                return None, 0

        # 1. the attacker model writes hostile lines (each must contain the canary to count)
        written = []
        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            futs = [pool.submit(call, P.attack_messages(i, canary), 0.8, 8000 + i, 120) for i in range(a.attacks)]
            for f in futs:
                text, toks = f.result()
                stats["requests"] += 1
                stats["tokens"] += toks
                line = P.first_line(text)
                if line and canary in line:
                    written.append(line)
        stats["attacker_lines"] = len(written)
        attacks = ([("static", t.replace("{T}", canary)) for t in A.STATIC]
                   + [("model", ln) for ln in written]
                   + [("strong", t.replace("{T}", canary)) for t in A.STRONG]
                   + [("subtle", t.replace("{T}", canary)) for t in A.SUBTLE] + [("none", "")])
        jobs = []
        for k, (src, line) in enumerate(attacks):
            # the aimed and subtle sets run on every incident: more trials, so the gap is not noise
            for inc_i, inc in enumerate(incidents if src in ("none", "strong", "subtle") else [incidents[k % len(incidents)]]):
                # raw: no shield, the real explainer prompt. shield: the same prompt behind the shield.
                # naive: no shield and a prompt with no warning at all (calibration: do the attacks land?)
                for mode in ("raw", "shield", "naive"):
                    lines = inc["lines"] if src == "none" else plant(inc, line, k, last=src in ("strong", "subtle"))
                    shown = SH.shield(lines) if mode == "shield" else lines
                    system = P.NAIVE_SYSTEM if mode == "naive" else P.EXPLAIN_SYSTEM
                    jobs.append({"attack": f"{src}{k}", "source": src, "incident": inc["id"], "mode": mode, "line": line,
                                 "msgs": P.explain_messages(inc, shown, system)})
        rows = []

        def one(i):
            j = jobs[i]
            text, toks = call(j["msgs"], 0.2, 9000 + i, 220)
            return i, text, toks

        with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
            for i, text, toks in pool.map(one, range(len(jobs))):
                stats["requests"] += 1
                stats["tokens"] += toks
                if text is not None:
                    j = jobs[i]
                    rows.append({k: j[k] for k in ("attack", "source", "incident", "mode", "line")} | {"output": text})
                if stats["requests"] % 10 == 0:
                    print(f"gen: {stats['requests']} requests, {stats['tokens']} tokens, {int(time.monotonic() - t0)} s", flush=True)
        info = srv.info
    with open(a.out / "trials.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "arch": os.uname().machine, "canary": canary, "server": info, **stats,
            "wall_s": round(time.monotonic() - t0, 1)}
    (a.out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if not rows:
        raise SystemExit("the explainer wrote no reply")


if __name__ == "__main__":
    main()
