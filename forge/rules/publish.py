"""Publish job J's accepted rules. Only the publish job runs this; it is the only job that can write.

    python3 -m forge.rules.publish --out forge-out --repo OWNER/NAME --run-url URL --run-id N \
        --flynnos-repo OWNER/NAME --flynnos-commit SHA

* With FORGE_FLYNNOS_TOKEN set (a fine-grained token for the flynnos repo that
  Flynn creates, never handled by Claude): push a branch there that adds the
  rules and the evidence under docs/forge/rules/ and open a DRAFT pull
  request labelled `forge`. Auto-merge is never turned on.
* Without it: open one issue here, labelled `forge`, with the evidence.
Nothing is published when no rule was accepted.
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


def md(a):
    p = Path(a.out) / "board.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def files(a):
    out = Path(a.out)
    got = {"rules.toml": (out / "rules.toml").read_text(encoding="utf-8"), "board.md": md(a)}
    return got


def body(a):
    return "\n".join([
        "Log parsers and scrubber rules written by small free models and kept only because a plain program proved each one on "
        "the regex engine the scrubber uses: labelled examples match, nothing it should not touch changes, and a timing fuzz "
        f"finds no slow input. Run: {a.run_url}", "",
        "Nothing here is wired into kora-core. A person reads each rule and decides. Forge never merges this.", "",
        md(a)[:6000]])


def open_pr(a, fs):
    token = os.environ["FORGE_FLYNNOS_TOKEN"]
    env = {"GH_TOKEN": token, "GIT_TERMINAL_PROMPT": "0", "TZ": "UTC"}
    ensure_label(a.flynnos_repo, env)
    branch = f"forge/rules-{a.run_id}"
    with tempfile.TemporaryDirectory() as td:
        d = os.path.join(td, "flynnos")
        run(["gh", "repo", "clone", a.flynnos_repo, d, "--", "--filter=blob:none", "--no-checkout"], env)
        run(["git", "checkout", "-q", "-b", branch, a.flynnos_commit], env, d)
        dest = Path(d) / "docs" / "forge" / "rules"
        dest.mkdir(parents=True, exist_ok=True)
        for n, t in fs.items():
            (dest / n).write_text(t, encoding="utf-8")
        run(["git", "add", "docs/forge/rules"], env, d)
        name, mail = IDENTITY
        run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-q", "-m",
             f"Forge: proven parser and scrubber rules with evidence (run {a.run_id})"], env, d)
        run(["git", "push", "-q", "origin", branch], env, d)
        return run(["gh", "pr", "create", "--repo", a.flynnos_repo, "--draft", "--head", branch, "--label", LABEL[0],
                    "--title", "forge: proven parser and scrubber rules (labelled examples, timing fuzz)", "--body", body(a)], env, d).strip()


def open_issue(a, fs):
    ensure_label(a.repo, {})
    parts = [f"Forge job J built proven rules for `{a.flynnos_repo}`. No `FORGE_FLYNNOS_TOKEN` secret is set, so no pull "
             f"request was opened. Run: {a.run_url}", "", "The rules are `rules.toml` in the `forge-board-rules` artifact "
             "of that run. Never merged by itself.", "", md(a)[:8000]]
    return run(["gh", "issue", "create", "--repo", a.repo, "--label", LABEL[0],
                "--title", f"forge: proven rules ready for review (run {a.run_id})",
                "--body", "\n".join(parts)[:MAX_BODY]]).strip()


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
    board = json.loads((out / "board.json").read_text(encoding="utf-8")) if (out / "board.json").is_file() else {}
    if not board.get("accepted") or not (out / "rules.toml").is_file():
        print("publish: no rule was accepted, nothing written")
        return 0
    fs = files(a)
    url = open_pr(a, fs) if os.environ.get("FORGE_FLYNNOS_TOKEN") else open_issue(a, fs)
    print(f"publish: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
