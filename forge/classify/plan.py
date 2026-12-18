"""Check the inputs of job G and print GITHUB_OUTPUT lines."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402

PINS = Path(__file__).resolve().parent / "pins.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--limit", default="0", help="cap on lines labelled (0: all)")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        pin = json.loads(PINS.read_text(encoding="utf-8"))["flynnos"]
        if not re.fullmatch(r"[0-9a-f]{40}", pin["commit"]):
            raise ValueError("the flynnos pin must be a full sha")
        limit = int(a.limit)
        if not 0 <= limit <= 2000:
            raise ValueError("limit 0..2000")
        matrix = fetch.plan(a.models)
    except (ValueError, SystemExit, KeyError) as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    lines = [f"matrix={json.dumps(matrix, separators=(',', ':'))}", f"limit={limit}",
             f"flynnos_repo={pin['repo']}", f"flynnos_commit={pin['commit']}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
