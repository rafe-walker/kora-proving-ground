"""Pick the flynnos commit a Forge job tests, and record it.

    python3 -m forge.flynnos_ref resolve --pins forge/dialect/pins.json --job forge-dialect-fuzz
    python3 -m forge.flynnos_ref stamp --dir forge-out --job forge-dialect-fuzz --sha SHA --source main --result success
    python3 -m forge.flynnos_ref build-failed --dir build-failed --job forge-dialect-fuzz --sha SHA --source main

Rules for `resolve` (environment: EVENT_NAME, IN_FLYNNOS_REF):
* a non-empty IN_FLYNNOS_REF (the workflow_dispatch input) wins: a full sha is
  used as it is, a branch or tag name is looked up with `git ls-remote`;
* otherwise a `schedule` run tests the head of main of the (public) flynnos repo;
* otherwise (a plain dispatch) the sha in pins.json is kept.

Python standard library and git only. Nothing here reads a secret.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+")
REF = re.compile(r"[A-Za-z0-9_./\-]{1,100}")
JOB = re.compile(r"[a-z0-9\-]{1,60}")


def ls_remote(repo, ref):
    """The sha a ref points at on the public remote, or None."""
    out = subprocess.run(["git", "ls-remote", f"https://github.com/{repo}.git", ref],
                         capture_output=True, text=True, timeout=120, check=False,
                         env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if out.returncode:
        return None
    for line in out.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if SHA.fullmatch(sha) and name == ref:
            return sha
    return None


def resolve(repo, pinned, event, ref_input="", remote=ls_remote):
    """-> {"repo", "commit", "source": "pin"|"main"|"ref", "ref"}; raises ValueError."""
    if not REPO.fullmatch(repo):
        raise ValueError("bad flynnos repo name")
    if not SHA.fullmatch(pinned):
        raise ValueError("the flynnos pin must be a full sha")
    ref_input = (ref_input or "").strip()
    if ref_input:
        if SHA.fullmatch(ref_input):
            return {"repo": repo, "commit": ref_input, "source": "ref", "ref": ref_input}
        if not REF.fullmatch(ref_input) or ".." in ref_input:
            raise ValueError("flynnos_ref must be a full sha, a branch or a tag name")
        for full in (f"refs/heads/{ref_input}", f"refs/tags/{ref_input}"):
            sha = remote(repo, full)
            if sha:
                return {"repo": repo, "commit": sha, "source": "ref", "ref": ref_input}
        raise ValueError(f"flynnos_ref {ref_input!r} was not found in {repo}")
    if event == "schedule":
        sha = remote(repo, "refs/heads/main")
        if not sha:
            raise ValueError(f"could not read the head of main of {repo}")
        return {"repo": repo, "commit": sha, "source": "main", "ref": "main"}
    return {"repo": repo, "commit": pinned, "source": "pin", "ref": "pins.json"}


def describe(job, r):
    how = {"main": "head of main at the start of the run", "pin": "the sha pinned in the repo",
           "ref": f"the requested ref {r['ref']}"}[r["source"]]
    return f"Tested flynnos sha for {job}: `{r['commit']}` ({how}; `{r['repo']}`)."


def _append(env_name, text):
    path = os.environ.get(env_name)
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


def cmd_resolve(a):
    pin = json.loads(Path(a.pins).read_text(encoding="utf-8"))["flynnos"]
    try:
        r = resolve(pin["repo"], pin["commit"], os.environ.get("EVENT_NAME", ""), os.environ.get("IN_FLYNNOS_REF", ""))
    except ValueError as exc:
        print(f"flynnos ref: {exc}", file=sys.stderr)
        return 2
    lines = [f"flynnos_repo={r['repo']}", f"flynnos_commit={r['commit']}", f"flynnos_source={r['source']}"]
    if pin.get("rust"):  # only some pins name a toolchain (forge/classify/pins.json does not)
        lines.append(f"rust={pin['rust']}")
    _append("GITHUB_OUTPUT", "\n".join(lines) + "\n")
    _append("GITHUB_STEP_SUMMARY", describe(a.job, r) + "\n\n")
    print("\n".join(lines))
    return 0


def cmd_stamp(a):
    """Write tested.json next to the results and add flynnos_sha to the board file."""
    out = Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"v": 1, "job": a.job, "flynnos_sha": a.sha, "source": a.source, "result": a.result,
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "round_id": os.environ.get("FORGE_ROUND_ID", ""), "round_seed": os.environ.get("FORGE_ROUND_SEED", "")}
    (out / "tested.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    _append("GITHUB_STEP_SUMMARY", f"Tested flynnos sha for {a.job}: `{a.sha}` ({a.source}), job result: {a.result or 'unknown'}.\n\n")
    for name in ("board.json", "scores.json", "evidence.json", "scoreboard.json"):
        p = out / name
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(data, dict):
                data["flynnos_sha"] = a.sha
                data["flynnos_source"] = a.source
                p.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return 0


def cmd_build_failed(a):
    """flynnos did not build or its baseline failed: its own result, not a Kora miss."""
    out = Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"v": 1, "job": a.job, "result": "build_failed", "flynnos_sha": a.sha, "source": a.source,
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "detail": "flynnos did not build (or its own tests failed before any Forge work); nothing was scored"}
    (out / "build-failed.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    _append("GITHUB_STEP_SUMMARY", f"**build_failed**: flynnos `{a.sha}` ({a.source}) did not build for {a.job}. "
                                   "This is not a Kora miss; nothing was scored.\n\n")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve")
    r.add_argument("--pins", required=True)
    r.add_argument("--job", required=True)
    for name in ("stamp", "build-failed"):
        s = sub.add_parser(name)
        s.add_argument("--dir", required=True)
        s.add_argument("--job", required=True)
        s.add_argument("--sha", required=True)
        s.add_argument("--source", default="pin", choices=["pin", "main", "ref"])
        if name == "stamp":
            s.add_argument("--result", default="")
    a = ap.parse_args(argv)
    if not JOB.fullmatch(a.job) or (hasattr(a, "sha") and not SHA.fullmatch(a.sha)):
        print("bad job name or sha", file=sys.stderr)
        return 2
    return {"resolve": cmd_resolve, "stamp": cmd_stamp, "build-failed": cmd_build_failed}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
