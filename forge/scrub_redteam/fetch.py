"""Download the pinned llama.cpp build and one pinned model, and check both
against their sha256 before anything uses them.

    python3 -m forge.scrub_redteam.fetch llama --dest llama-bin
    python3 -m forge.scrub_redteam.fetch model --id qwen35-4b --dest models
    python3 -m forge.scrub_redteam.fetch plan --models a,b   # matrix JSON

The model URL is built from the registry's repo, revision and file, never
from input. curl is called with an argument list (no shell).
"""
import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "models.json"


def registry():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def model_row(mid):
    for m in registry()["models"]:
        if m["id"] == mid:
            return m
    raise SystemExit(f"unknown model id {mid!r}; known: {', '.join(m['id'] for m in registry()['models'])}")


def sha256_file(path, label=""):
    h = hashlib.sha256()
    size = Path(path).stat().st_size
    done = 0
    step = max(size // 10, 1)
    nxt = step
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
            done += len(chunk)
            if done >= nxt:
                print(f"sha256 {label}: {100 * done // size}%", flush=True)
                nxt += step
    return h.hexdigest()


def curl(url, dest):
    subprocess.run(["curl", "-fL", "--retry", "5", "--retry-delay", "5", "--no-progress-meter",
                    "-o", str(dest), url], check=True)


def fetch_llama(dest):
    arch = platform.machine()
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(arch, arch)
    pin = registry()["llama_cpp"][arch]
    dest = Path(dest)
    with tempfile.TemporaryDirectory() as td:
        tgz = Path(td) / "llama.tgz"
        curl(pin["url"], tgz)
        got = sha256_file(tgz, "llama.cpp")
        if got != pin["sha256"]:
            raise SystemExit(f"llama.cpp sha256 mismatch: got {got}, pinned {pin['sha256']}")
        out = Path(td) / "x"
        with tarfile.open(tgz) as t:
            if hasattr(tarfile, "data_filter"):
                t.extractall(out, filter="data")
            else:
                t.extractall(out)  # noqa: S202 (pinned and checked tarball)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(out / pin["dir"]), str(dest))
    (dest / "llama-server").chmod(0o755)
    print(f"llama.cpp {pin['release']} for {arch}: sha256 ok")
    return pin


def fetch_model(mid, dest):
    m = model_row(mid)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / m["file"]
    if path.exists() and path.stat().st_size == m["size_bytes"]:
        print(f"{mid}: using the cached file")
    else:
        url = f"https://huggingface.co/{m['repo']}/resolve/{m['revision']}/{m['file']}?download=true"
        print(f"{mid}: downloading {m['size_bytes'] / 2**30:.2f} GiB at revision {m['revision'][:12]}", flush=True)
        curl(url, path)
    got = sha256_file(path, mid)
    if got != m["sha256"]:
        path.unlink()
        raise SystemExit(f"{mid}: sha256 mismatch: got {got}, pinned {m['sha256']}")
    print(f"{mid}: sha256 ok ({got[:12]})")
    return path


def plan(models_arg):
    reg = registry()
    ids = [x.strip() for x in (models_arg or "").split(",") if x.strip()] or reg["default_models"]
    if len(ids) > 4:
        raise SystemExit("at most 4 models per run")
    rows = []
    for mid in ids:
        m = model_row(mid)
        rows.append({"model": mid, "file": m["file"], "sha256": m["sha256"], "cache": bool(m.get("cache"))})
    return {"include": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("llama")
    a1.add_argument("--dest", required=True)
    a2 = sub.add_parser("model")
    a2.add_argument("--id", required=True)
    a2.add_argument("--dest", required=True)
    a3 = sub.add_parser("plan")
    a3.add_argument("--models", default="")
    a = ap.parse_args(argv)
    if a.cmd == "llama":
        fetch_llama(a.dest)
    elif a.cmd == "model":
        fetch_model(a.id, a.dest)
    else:
        print(json.dumps(plan(a.models), separators=(",", ":")))


if __name__ == "__main__":
    sys.exit(main())
