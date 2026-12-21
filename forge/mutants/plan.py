"""Plan a Forge job B run: check the workflow inputs.

    python3 -m forge.mutants.plan --targets scrub,drain --models qwen35-4b \
        --count 6 --samples 2 [--shards 8 | --shard 0/8]

Prints GITHUB_OUTPUT lines. Inputs are checked here, in a job with no
secrets, before any is used in a shell: the target names must be keys of
pins.json "targets", the model ids come from forge/models.json.

The mutants job runs as N parallel shards (default 24, a cap of 35 minutes each; a finished
shard is cached per content of the crates under test, so only the first round on that code pays for it).
`--shards N` picks N; `--shard K/N` runs the one slice K of N instead.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402

HERE = Path(__file__).resolve().parent
PINS = HERE / "pins.json"
DEFAULT_SHARDS = 24
MAX_SHARDS = 32
GENERATE_LEGS = 4  # the model's replies are written by this many parallel legs (FT-1290)
DEFAULT_CAP_MINUTES = 35
FILE_RE = re.compile(r"crates/[a-z][a-z0-9-]*/src/[A-Za-z0-9_]+\.rs")


def pins():
    p = json.loads(PINS.read_text(encoding="utf-8"))
    for key, val in (("flynnos", p["flynnos"]["commit"]), ("smoke", p["smoke"]["commit"])):
        if not re.fullmatch(r"[0-9a-f]{40}", val):
            raise ValueError(f"the {key} pin must be a full sha")
    for files in p["targets"].values():
        for f in files:
            if not FILE_RE.fullmatch(f):
                raise ValueError(f"bad target file {f!r} in pins.json")
    return p


def legs_for(models):
    """The generate matrix legs arg: every model in `models` cut into GENERATE_LEGS legs."""
    ids = [m.strip() for m in (models or "").split(",") if m.strip()] or fetch.registry()["default_models"]
    return ",".join(f"{m}={GENERATE_LEGS}" for m in ids)


def shard_matrix(shards, shard):
    """The matrix of mutants shards: every slice K of N, or the one slice given."""
    if shard:
        k, n = (int(x) for x in shard.split("/"))
        return {"include": [{"k": k, "n": n}]}
    n = int(shards)
    return {"include": [{"k": k, "n": n} for k in range(n)]}


def check(targets, models, count, samples, shard, shards="", cap=""):
    p = pins()
    problems = []
    names = [t.strip() for t in targets.split(",") if t.strip()] or list(p["targets"])
    for n in names:
        if n not in p["targets"]:
            problems.append(f"unknown target {n!r}; known: {', '.join(p['targets'])}")
    try:
        count = int(count)
        samples = int(samples)
        if not 1 <= count <= 40 or not 1 <= samples <= 8:
            raise ValueError
    except (TypeError, ValueError):
        problems.append("count must be 1..40 and samples 1..8")
    shard = (shard or "").strip()
    if shard and not re.fullmatch(r"\d{1,2}/\d{1,2}", shard):
        problems.append("shard must look like 0/8")
    if shard:
        k, n = (int(x) for x in shard.split("/"))
        if n < 1 or k >= n:
            problems.append("shard K/N needs K < N")
    shards = str(shards or "").strip() or str(DEFAULT_SHARDS)
    if not re.fullmatch(r"\d{1,2}", shards) or not 1 <= int(shards) <= MAX_SHARDS:
        problems.append(f"shards must be 1..{MAX_SHARDS}")
    cap = str(cap or "").strip() or str(DEFAULT_CAP_MINUTES)
    if not re.fullmatch(r"\d{1,2}", cap) or not 1 <= int(cap) <= 85:
        problems.append("cap must be 1..85 minutes")
    try:
        matrix = fetch.plan(models, legs_for(models))
    except SystemExit as exc:
        problems.append(str(exc))
        matrix = None
    if problems:
        raise ValueError("; ".join(problems))
    files = [f for n in names for f in p["targets"][n]]
    pkgs = sorted({p["packages"]["/".join(f.split("/")[:2])] for f in files})
    return {"matrix": matrix, "shard_matrix": shard_matrix(shards, shard), "cap_minutes": int(cap), "files": files, "packages": pkgs, "count": count, "samples": samples,
            "shard": shard, "flynnos_repo": p["flynnos"]["repo"], "flynnos_commit": p["flynnos"]["commit"],
            "rust": p["flynnos"]["rust"], "smoke_repo": p["smoke"]["repo"], "smoke_commit": p["smoke"]["commit"],
            "cargo_mutants": p["cargo_mutants"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--targets", default="")
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--count", default="6")
    ap.add_argument("--samples", default="2")
    ap.add_argument("--shard", default="", help="one slice K/N only; wins over --shards")
    ap.add_argument("--cap", default="", help=f"minutes a shard may run cargo-mutants (default {DEFAULT_CAP_MINUTES})")
    ap.add_argument("--shards", default="", help=f"how many parallel shards (default {DEFAULT_SHARDS})")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        r = check(a.targets, a.models, a.count, a.samples, a.shard, a.shards, a.cap)
    except ValueError as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    lines = [f"matrix={json.dumps(r['matrix'], separators=(',', ':'))}",
             f"files={','.join(r['files'])}", f"packages={','.join(r['packages'])}",
             f"count={r['count']}", f"samples={r['samples']}", f"shard={r['shard']}",
             f"cap_minutes={r['cap_minutes']}",
             f"shard_ks={','.join(str(x['k']) for x in r['shard_matrix']['include'])}",
             f"shard_matrix={json.dumps(r['shard_matrix'], separators=(',', ':'))}",
             f"flynnos_repo={r['flynnos_repo']}", f"flynnos_commit={r['flynnos_commit']}", f"rust={r['rust']}",
             f"smoke_repo={r['smoke_repo']}", f"smoke_commit={r['smoke_commit']}",
             f"cargo_mutants={r['cargo_mutants']}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
