"""Publish job E's accepted playbook drafts. Only the publish job runs this; it is the only job that can write.

    python3 -m forge.draft.publish --out forge-out --repo OWNER/NAME --run-url URL --run-id N \
        --flynnos-repo OWNER/NAME --flynnos-commit SHA

* With FORGE_FLYNNOS_TOKEN set (a fine-grained token for the flynnos repo that
  Flynn creates, never handled by Claude): push a branch there that adds each
  accepted draft under docs/forge/playbook-drafts/ and open a DRAFT pull
  request labelled `forge`. Auto-merge is never turned on. The files are not
  wired into the starter pack; a person decides that.
* Without it: open one issue here, labelled `forge`, holding the drafts and
  the evidence.
Nothing is published when no draft was accepted.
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


def drafts(a):
    return {p.name: p.read_text(encoding="utf-8") for p in sorted((Path(a.out) / "accepted").glob("*.toml"))}


def body(a):
    return "\n".join([
        "Playbooks drafted by small free models and kept only because kora-core's own loader took each one (actions on the "
        "allowlist, checks on the list), each is warn-only, matches the problem it was written for, and matches no line "
        f"of any other scenario or noise scenario. Run: {a.run_url}", "",
        "Nothing here is wired into Kora. A person reads each one, and mode stays warn. Forge never merges this.", "",
        md(a)[:6000]])


def open_pr(a, files):
    token = os.environ["FORGE_FLYNNOS_TOKEN"]
    env = {"GH_TOKEN": token, "GIT_TERMINAL_PROMPT": "0", "TZ": "UTC"}
    ensure_label(a.flynnos_repo, env)
    branch = f"forge/playbook-drafts-{a.run_id}"
    with tempfile.TemporaryDirectory() as td:
        d = os.path.join(td, "flynnos")
        run(["gh", "repo", "clone", a.flynnos_repo, d, "--", "--filter=blob:none", "--no-checkout"], env)
        run(["git", "checkout", "-q", "-b", branch, a.flynnos_commit], env, d)
        dest = Path(d) / "docs" / "forge" / "playbook-drafts"
        dest.mkdir(parents=True, exist_ok=True)
        for n, t in files.items():
            (dest / n).write_text(t, encoding="utf-8")
        run(["git", "add", "docs/forge/playbook-drafts"], env, d)
        name, mail = IDENTITY
        run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-q", "-m",
             f"Forge: {len(files)} drafted warn-only playbooks with replay evidence (run {a.run_id})"], env, d)
        run(["git", "push", "-q", "origin", branch], env, d)
        return run(["gh", "pr", "create", "--repo", a.flynnos_repo, "--draft", "--head", branch, "--label", LABEL[0],
                    "--title", f"forge: {len(files)} drafted playbooks (warn-only, with replay evidence)",
                    "--body", body(a)], env, d).strip()


def open_issue(a, files):
    ensure_label(a.repo, {})
    parts = [f"Forge job E drafted {len(files)} warn-only playbooks for `{a.flynnos_repo}` at `{a.flynnos_commit[:12]}`. "
             f"No `FORGE_FLYNNOS_TOKEN` secret is set, so no pull request was opened. Run: {a.run_url}", "",
             "Put each in `docs/forge/playbook-drafts/` by hand if wanted. Never merged by itself.", "", md(a)[:6000]]
    for n, t in files.items():
        parts += [f"### {n}", "```toml", t.replace("```", "'''")[:3000], "```"]
    return run(["gh", "issue", "create", "--repo", a.repo, "--label", LABEL[0],
                "--title", f"forge: {len(files)} drafted playbooks ready for review (run {a.run_id})",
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
    files = drafts(a)
    if not files:
        print("publish: no accepted draft, nothing written")
        return 0
    url = open_pr(a, files) if os.environ.get("FORGE_FLYNNOS_TOKEN") else open_issue(a, files)
    print(f"publish: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
