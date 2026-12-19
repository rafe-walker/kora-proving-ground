"""Publish job C's accepted scenarios. Only the publish job runs this.

    python3 -m forge.factory.publish --out verdict-out --repo OWNER/NAME --run-id N --run-url URL

Opens one DRAFT pull request in this repo labelled `forge` that adds the
accepted scenarios/*.toml files. If the repository does not let Actions create
pull requests, one issue labelled `forge` carries the files instead. Nothing
is merged by Forge. Nothing is published when no scenario was accepted.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

LABEL = ("forge", "5319e7", "Made by Kora Forge; a person reviews it, it is never merged by itself")
IDENTITY = ("Joshua Bryan", "45343084+rafe-walker@users.noreply.github.com")


def run(args, check=True):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", check=False)
    if check and r.returncode:
        raise RuntimeError(f"{args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def ensure_label(repo):
    have = json.loads(run(["gh", "label", "list", "--repo", repo, "--limit", "200", "--json", "name"]) or "[]")
    if LABEL[0] not in {x["name"] for x in have}:
        run(["gh", "label", "create", LABEL[0], "--repo", repo, "--color", LABEL[1], "--description", LABEL[2]])


def body(a, board):
    md = (Path(a.out) / "board.md").read_text(encoding="utf-8")[:6000]
    return (f"{board['accepted']} new scenarios, written by small free models and kept only because the harness proved "
            f"each one in a fresh container: it injected, wrote its expected log lines, repaired, and passed the scrub. "
            f"Run: {a.run_url}\n\nReview them like any scenario (are the lines realistic, is the playbook right?). "
            f"Forge never merges this, auto-merge is off.\n\n{md}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--run-url", required=True)
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo) or not re.fullmatch(r"\d+", a.run_id):
        raise SystemExit("bad argument")
    out = Path(a.out)
    board = json.loads((out / "board.json").read_text(encoding="utf-8"))
    # Never promote a rejected scenario, even if a file for it is in the folder.
    refused = {r["id"] for r in board.get("rejected", [])}
    files = [f for f in sorted((out / "scenarios").glob("fg-*.toml")) if f.stem not in refused]
    if not files:
        print("publish: no accepted scenario, nothing written")
        return 0
    ensure_label(a.repo)
    branch = f"forge/scenarios-{a.run_id}"
    title = f"forge: {len(files)} new scenarios (run {a.run_id})"
    try:
        name, mail = IDENTITY
        env = dict(os.environ, TZ="UTC")
        sh = lambda *c: subprocess.run(c, check=True, capture_output=True, text=True, env=env)  # noqa: E731
        sh("git", "checkout", "-q", "-b", branch)
        for f in files:
            dest = Path("scenarios") / f.name
            dest.write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
            sh("git", "add", str(dest))
        sh("git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-q", "-m", title)
        sh("git", "push", "-q", "origin", branch)
        url = run(["gh", "pr", "create", "--repo", a.repo, "--draft", "--head", branch, "--label", LABEL[0],
                   "--title", title, "--body", body(a, board)]).strip()
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        detail = (getattr(exc, "stderr", "") or str(exc)).strip()[:200]
        text = "\n\n".join(f"`scenarios/{f.name}`:\n```toml\n{f.read_text(encoding='utf-8')}```" for f in files)
        url = run(["gh", "issue", "create", "--repo", a.repo, "--label", LABEL[0], "--title", title,
                   "--body", body(a, board) + f"\n\nNo pull request could be opened ({detail}). The files:\n\n{text}"]).strip()
    print(f"publish: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
