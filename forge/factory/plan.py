"""Check the workflow inputs of job C and print GITHUB_OUTPUT lines."""
import argparse
import json
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import fetch  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--count", default="8")
    ap.add_argument("--max-run", default="4")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        count, max_run = int(a.count), int(a.max_run)
        if not (1 <= count <= 64 and 1 <= max_run <= 12):
            raise ValueError("count must be 1..64 and max_run 1..12")
        matrix = fetch.plan(a.models)
    except (ValueError, SystemExit) as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    lines = [f"matrix={json.dumps(matrix, separators=(',', ':'))}", f"count={count}", f"max_run={max_run}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
