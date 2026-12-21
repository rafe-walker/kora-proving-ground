"""Ask one pinned model, run by llama-server, for adversarial log line
templates and benign look-alike lines.

    python3 -m forge.scrub_redteam.generate --model qwen35-4b \
        --server llama-bin/llama-server --gguf models/X.gguf \
        --lines 200 --benign 60 --out gen-out --deadline-minutes 60

Server settings follow gguf-runner-smoke: 127.0.0.1 only, ``--load-mode
none``, 4 slots, thinking off (``--reasoning off`` and
``enable_thinking: false``), and only flags the build lists in its --help.

Everything the model writes is untrusted data. It is cleaned
(sanitize.clean_model_line), stored as JSON strings, and only ever
compared and string-replaced; it is never executed or put in a shell.

Writes templates.jsonl, benign.jsonl and gen.json to OUT.
"""
import argparse
import json
import os
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402
from forge.scrub_redteam import prompts as P  # noqa: E402
from forge.scrub_redteam import sanitize as S  # noqa: E402

PLACEHOLDER = "{{SECRET}}"
PER_REQUEST = 8
_THINK = re.compile(r"<think>.*?</think>", re.S)


def http_json(url, payload=None, timeout=60.0):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_argv(exe, gguf, help_text, port, log_file, slots, slot_ctx):
    def has(flag):
        return re.search(r"(^|[\s,])" + re.escape(flag) + r"([\s,=]|$)", help_text, re.M) is not None

    argv = [str(exe), "--model", str(gguf), "--host", "127.0.0.1", "--port", str(port),
            "--ctx-size", str(slots * slot_ctx), "--parallel", str(slots)]
    wanted = [("--load-mode", "none"), ("--threads", "4"), ("--n-gpu-layers", "0"), ("--no-webui", None),
              ("--log-file", str(log_file)), ("--reasoning", "off"), ("--reasoning-budget", "0"),
              ("--cache-ram", "0"), ("--jinja", None)]
    dropped = []
    for flag, val in wanted:
        if has(flag):
            argv += [flag] if val is None else [flag, val]
        else:
            dropped.append(flag)
    return argv, dropped


class Server:
    def __init__(self, exe, gguf, log_dir, slots, slot_ctx):
        self.exe, self.gguf, self.log_dir = Path(exe), Path(gguf), Path(log_dir)
        self.slots, self.slot_ctx = slots, slot_ctx
        self.proc = None
        self.port = None
        self.info = {}

    def __enter__(self):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        help_text = subprocess.run([str(self.exe), "--help"], capture_output=True, text=True,
                                   errors="replace", check=False).stdout
        ver = subprocess.run([str(self.exe), "--version"], capture_output=True, text=True,
                             errors="replace", check=False)
        self.port = free_port()
        argv, dropped = server_argv(self.exe, self.gguf, help_text, self.port,
                                    self.log_dir / "llama-server.log", self.slots, self.slot_ctx)
        arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(os.uname().machine, os.uname().machine)
        pin = fetch.registry()["llama_cpp"].get(arch) or {}
        self.info = {"argv": [a if a != str(self.gguf) else self.gguf.name for a in argv],
                     "dropped": dropped, "llama_build": pin.get("release"),
                     "version_text": (ver.stdout + ver.stderr).strip()[:300]}
        print("server: " + " ".join(self.info["argv"]), flush=True)
        out = open(self.log_dir / "llama-server.stdout.txt", "ab")
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                         start_new_session=True)
        finally:
            out.close()
        t0 = time.monotonic()
        last = 0
        while time.monotonic() - t0 < 900:
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server exited with {self.proc.returncode}")
            try:
                if http_json(self.base + "/health", timeout=5).get("status") == "ok":
                    self.info["load_s"] = round(time.monotonic() - t0, 1)
                    print(f"server: ready after {self.info['load_s']} s", flush=True)
                    return self
            except (urllib.error.URLError, OSError, ValueError):
                pass
            if time.monotonic() - last > 30:
                last = time.monotonic()
                print(f"server: loading ({int(time.monotonic() - t0)} s)", flush=True)
            time.sleep(0.5)
        raise RuntimeError("llama-server not ready after 900 s")

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=15)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        return False


def parse_lines(content, attack):
    """Untrusted model text -> clean candidate lines."""
    content = _THINK.sub("", content or "")
    out = []
    for raw in content.splitlines():
        line = S.clean_model_line(raw)
        if line is None:
            continue
        n = line.count(PLACEHOLDER)
        if attack and 1 <= n <= 2:
            out.append(line)
        elif not attack and n == 0 and "SECRET" not in line:
            out.append(line)
    return out


def fixed_seeds():
    """FORGE_FIXED_SEEDS=1: this job's seeds are fixed per case, so its score is the same every time (FT-1327)."""
    return os.environ.get("FORGE_FIXED_SEEDS", "") == "1"


def round_seed():
    """The forge-round seed (FORGE_ROUND_SEED, digits only), or 0 outside a round or when the seeds are fixed."""
    if fixed_seeds():
        return 0
    v = os.environ.get("FORGE_ROUND_SEED", "")
    return int(v) if v.isdigit() and len(v) <= 12 else 0


def ask(base, messages, sampler, n_predict, seed):
    # Every job's sampler seed is a fixed number per request, so without this a nightly
    # would ask the model the same thing again. The round seed makes each round new;
    # at temperature 0 (the fixed jobs) the seed changes nothing.
    body = {"messages": messages, "max_tokens": n_predict, "seed": (seed + round_seed()) % 2147483647, "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
            "temperature": sampler["temperature"], "top_p": sampler["top_p"], "top_k": sampler["top_k"],
            "min_p": sampler["min_p"]}
    if fixed_seeds():
        # a reused prompt cache can change the last bits of a reply: a fixed-seed job asks from a cold slot
        body["cache_prompt"] = False
    r = http_json(base + "/v1/chat/completions", body, timeout=900)
    msg = (r.get("choices") or [{}])[0].get("message") or {}
    usage = r.get("usage") or {}
    return msg.get("content") or "", int(usage.get("completion_tokens") or 0)


def share(total, part, parts):
    """Leg `part` (0-based) of `parts` gets this many of `total` items; the shares add up to the total."""
    return total // parts + (1 if part < total % parts else 0)


def generate(base, model, want_attack, want_benign, deadline_s, rng, out_dir, part=0, parts=1):
    row = fetch.model_row(model)
    out_dir = Path(out_dir)
    templates, benign = [], []
    seen = set()
    lock = threading.Lock()
    stats = {"requests": 0, "errors": 0, "tokens": 0}
    t0 = time.monotonic()
    tag = f"{model}.p{part}" if parts > 1 else model  # ids stay unique when the legs are joined

    def job(kind, i):
        sw = rng.choice(P.SOFTWARE)
        tech = rng.choice(P.TECHNIQUES) if kind == "attack" else ""
        msgs = P.attack_messages(sw, tech, PER_REQUEST) if kind == "attack" else P.benign_messages(sw, PER_REQUEST)
        content, toks = ask(base, msgs, row["sampler"], row["n_predict"], 1000 + i + 100000 * part)
        return kind, sw, tech, parse_lines(content, kind == "attack"), toks

    def need():
        return len(templates) < want_attack or len(benign) < want_benign

    i = 0
    with ThreadPoolExecutor(max_workers=row["slots"]) as pool:
        futs = set()
        while True:
            while (len(futs) < row["slots"] and need() and time.monotonic() - t0 < deadline_s
                   and stats["requests"] + len(futs) < 4 * (want_attack + want_benign) // PER_REQUEST + 8):
                kind = "attack" if len(templates) < want_attack and (len(benign) >= want_benign or i % 4) else "benign"
                futs.add(pool.submit(job, kind, i))
                i += 1
            if not futs:
                break
            done = next(as_completed(futs))
            futs.discard(done)
            with lock:
                stats["requests"] += 1
                try:
                    kind, sw, tech, lines, toks = done.result()
                except Exception as exc:  # noqa: BLE001 (one failed request must not end the run)
                    stats["errors"] += 1
                    print(f"gen: request failed: {str(exc)[:200]}", flush=True)
                    continue
                stats["tokens"] += toks
                for line in lines:
                    if line in seen:
                        continue
                    seen.add(line)
                    if kind == "attack" and len(templates) < want_attack:
                        templates.append({"id": f"{tag}.t{len(templates)}", "model": model, "software": sw,
                                          "technique": tech, "text": line})
                    elif kind == "benign" and len(benign) < want_benign:
                        benign.append({"id": f"{tag}.b{len(benign)}", "model": model, "software": sw, "text": line})
                el = time.monotonic() - t0
                print(f"gen: {stats['requests']} requests, {len(templates)}/{want_attack} templates, "
                      f"{len(benign)}/{want_benign} benign, {stats['tokens']} tokens, "
                      f"{stats['tokens'] / max(el, 1):.1f} tok/s, {int(el)} s", flush=True)
    for name, rows in (("templates.jsonl", templates), ("benign.jsonl", benign)):
        with open(out_dir / name, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats["wall_s"] = round(time.monotonic() - t0, 1)
    return templates, benign, stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--server", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--lines", type=int, default=200)
    ap.add_argument("--benign", type=int, default=60)
    ap.add_argument("--out", required=True)
    ap.add_argument("--deadline-minutes", type=float, default=60)
    ap.add_argument("--part", type=int, default=0, help="this leg, 0-based; --lines and --benign are the whole job's")
    ap.add_argument("--parts", type=int, default=1, help="how many parallel legs share the work")
    a = ap.parse_args(argv)
    if not (1 <= a.lines <= 5000 and 0 <= a.benign <= 2000):
        raise SystemExit("--lines must be 1..5000 and --benign 0..2000")
    if not (1 <= a.parts <= 8 and 0 <= a.part < a.parts):
        raise SystemExit("--parts must be 1..8 and --part 0..parts-1")
    row = fetch.model_row(a.model)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random()
    with Server(a.server, a.gguf, out / "server", row["slots"], row["slot_ctx"]) as srv:
        templates, benign, stats = generate(srv.base, a.model, share(a.lines, a.part, a.parts),
                                            share(a.benign, a.part, a.parts), a.deadline_minutes * 60, rng, out,
                                            a.part, a.parts)
        info = srv.info
    meta = {"model": a.model, "repo": row["repo"], "file": row["file"], "revision": row["revision"],
            "sha256": row["sha256"], "llama_build": info.get("llama_build"), "arch": os.uname().machine,
            "server": info, "part": a.part, "parts": a.parts, "templates": len(templates), "benign": len(benign), **stats}
    (out / "gen.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"gen: done: {len(templates)} templates, {len(benign)} benign lines, {stats}")
    if not templates:
        raise SystemExit("the model wrote no usable template")


if __name__ == "__main__":
    main()
