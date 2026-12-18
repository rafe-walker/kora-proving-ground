"""Publish job I's root-cause evidence. Only the publish job runs this.

    python3 -m forge.cause.publish --out forge-out --repo OWNER/NAME --run-url URL

One rolling issue labelled `forge` ("forge: root-cause picker evidence"):
created the first time, rewritten after each run, never closed by Forge. It
shows how often a small model names the true root cause of a cascade, against a plain heuristic.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

LABEL = ("forge", "5319e7", "Made by Kora Forge; a person reviews it, it is never merged by itself")
TITLE = "forge: root-cause picker evidence (job I)"


def run(args, check=True):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", check=False)
    if check and r.returncode:
        raise RuntimeError(f"{args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--run-url", required=True)
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo):
        raise SystemExit("bad repo")
    md = (Path(a.out) / "board.md").read_text(encoding="utf-8")
    body = (f"Forge job I asks a small model which line of a cascade of incident lines is the root cause, and compares it with "
            f"a plain layer heuristic and with chance. The truth is known by construction and a plain program counts; no model "
            f"grades anything. A measured second opinion next to Kora's dependency maps. Run: {a.run_url}\n\n"
            f"Forge rewrites this issue each run and never closes it.\n\n{md}")[:60000]
    have = json.loads(run(["gh", "label", "list", "--repo", a.repo, "--limit", "200", "--json", "name"]) or "[]")
    if LABEL[0] not in {x["name"] for x in have}:
        run(["gh", "label", "create", LABEL[0], "--repo", a.repo, "--color", LABEL[1], "--description", LABEL[2]])
    issues = json.loads(run(["gh", "issue", "list", "--repo", a.repo, "--label", LABEL[0], "--state", "open",
                             "--limit", "200", "--json", "number,title"]) or "[]")
    mine = [i for i in issues if i["title"] == TITLE]
    if mine:
        run(["gh", "issue", "edit", str(mine[0]["number"]), "--repo", a.repo, "--body", body])
        print(f"publish: updated issue {mine[0]['number']}")
    else:
        print("publish: " + run(["gh", "issue", "create", "--repo", a.repo, "--label", LABEL[0], "--title", TITLE,
                                  "--body", body]).strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
