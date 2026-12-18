"""Publish job B's result. Only the publish job runs this; it is the only job
that can write.

    python3 -m forge.mutants.publish --out forge-out --repo OWNER/NAME --run-url URL \
        --flynnos-repo OWNER/NAME --flynnos-commit SHA --run-id N

* With FORGE_FLYNNOS_TOKEN set (a fine-grained token for the flynnos repo
  that Flynn creates, never handled by Claude): push a branch there and open
  a DRAFT pull request labelled `forge` carrying the killing tests. Auto-merge
  is never turned on; a person reviews and merges.
* Without it: open one issue here, labelled `forge`, with the board and the
  patch, so nothing is lost and the owner can apply it.
Nothing is published when no test was accepted or the combined suites failed.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

LABEL = ("forge", "5319e7", "Made by Kora Forge; a person reviews it, it is never merged by itself")
IDENTITY = ("Joshua Bryan", "45343084+rafe-walker@users.noreply.github.com")
MAX_BODY = 60000


def run(args, env=None, cwd=None, check=True):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", check=False, cwd=cwd,
                       env=dict(os.environ, **(env or {})))
    if check and r.returncode:
        raise RuntimeError(f"{args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def ensure_label(repo, env):
    have = json.loads(run(["gh", "label", "list", "--repo", repo, "--limit", "200", "--json", "name"], env) or "[]")
    if LABEL[0] not in {x["name"] for x in have}:
        run(["gh", "label", "create", LABEL[0], "--repo", repo, "--color", LABEL[1], "--description", LABEL[2]], env)


def pr_body(board, run_url, board_md):
    t = board["totals"]
    return "\n".join([
        "Tests written by small free models and kept only because a plain program proved each one: it compiles, "
        "passes on this code five times, and fails when cargo-mutants plants a bug in the function it targets.",
        "", f"{t['killed_tasks']} of {t['tasks']} surviving mutants are now killed. Run: {run_url}", "",
        "Review it like any test: read each one and ask whether it checks real behaviour. Forge never merges "
        "this and auto-merge is off.", "", "```", board_md[:6000], "```"])


def md(a):
    p = Path(a.out) / "board.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def open_pr(a, board, patch_path):
    token = os.environ["FORGE_FLYNNOS_TOKEN"]
    env = {"GH_TOKEN": token, "GIT_TERMINAL_PROMPT": "0", "TZ": "UTC"}
    ensure_label(a.flynnos_repo, env)
    branch = f"forge/mutant-killers-{a.run_id}"
    with tempfile.TemporaryDirectory() as td:
        d = os.path.join(td, "flynnos")
        run(["gh", "repo", "clone", a.flynnos_repo, d, "--", "--filter=blob:none", "--no-checkout"], env)
        run(["git", "checkout", "-q", "-b", branch, a.flynnos_commit], env, d)
        run(["git", "apply", "--index", os.path.abspath(patch_path)], env, d)
        name, mail = IDENTITY
        n = board["patch"]["tests"]
        run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-q", "-m",
             f"Forge: {n} tests that kill surviving mutants (run {a.run_id})"], env, d)
        run(["git", "push", "-q", "origin", branch], env, d)
        url = run(["gh", "pr", "create", "--repo", a.flynnos_repo, "--draft", "--head", branch, "--label", LABEL[0],
                   "--title", f"forge: {n} mutant-killing tests for kora-core and tentacle-act",
                   "--body", pr_body(board, a.run_url, md(a))], env, d).strip()
    return url


def open_issue(a, board, patch_path):
    env = {}
    ensure_label(a.repo, env)
    patch = Path(patch_path).read_text(encoding="utf-8")
    body = [f"Forge job B found {board['totals']['killed_tasks']} killing tests for `{a.flynnos_repo}` at "
            f"`{a.flynnos_commit[:12]}`. No `FORGE_FLYNNOS_TOKEN` secret is set, so no pull request was opened. "
            f"Run: {a.run_url}", "", "Apply with `git apply forge.patch` on that commit, review, and open the PR by hand. "
            "Never merged by itself.", ""]
    body.append(md(a)[:8000])
    if len(patch) < MAX_BODY - 12000:
        body += ["<details><summary>forge.patch</summary>", "", "```diff", patch.replace("```", "'''"), "```", "</details>"]
    else:
        body.append("The patch is too long for an issue; it is the `killers.patch` file in the `forge-board-mutants` artifact.")
    return run(["gh", "issue", "create", "--repo", a.repo, "--label", LABEL[0],
                "--title", f"forge: killing tests ready for review (run {a.run_id})", "--body", "\n".join(body)]).strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--run-url", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--flynnos-repo", required=True)
    ap.add_argument("--flynnos-commit", required=True)
    a = ap.parse_args(argv)
    for v, pat in ((a.repo, r"[\w.-]+/[\w.-]+"), (a.flynnos_repo, r"[\w.-]+/[\w.-]+"),
                   (a.run_id, r"\d+"), (a.flynnos_commit, r"[0-9a-f]{40}")):
        if not re.fullmatch(pat, v):
            raise SystemExit(f"bad argument {v!r}")
    out = Path(a.out)
    board = json.loads((out / "board.json").read_text(encoding="utf-8"))
    patch = out / "killers.patch"
    if not patch.is_file() or not (board.get("patch") or {}).get("suites_ok"):
        print("publish: no killing test to offer, nothing written")
        return 0
    url = open_pr(a, board, patch) if os.environ.get("FORGE_FLYNNOS_TOKEN") else open_issue(a, board, patch)
    print(f"publish: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
