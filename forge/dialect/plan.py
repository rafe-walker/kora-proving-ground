"""Check the inputs of job D and print GITHUB_OUTPUT lines."""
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


def pins():
    p = json.loads(PINS.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9a-f]{40}", p["flynnos"]["commit"]):
        raise ValueError("the flynnos pin must be a full sha")
    if not re.fullmatch(r"\d+\.\d+\.\d+", p["flynnos"]["rust"]):
        raise ValueError("bad rust version")
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--seeds", default="0", help="how many seed lines to use (0: all that Kora matches)")
    ap.add_argument("--rewrites", default="8")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        p = pins()
        seeds, rewrites = int(a.seeds), int(a.rewrites)
        if not (0 <= seeds <= 100 and 2 <= rewrites <= 24):
            raise ValueError("seeds must be 0..100 and rewrites 2..24")
        matrix = fetch.plan(a.models)
    except (ValueError, SystemExit) as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    lines = [f"matrix={json.dumps(matrix, separators=(',', ':'))}", f"seeds={seeds}", f"rewrites={rewrites}",
             f"flynnos_repo={p['flynnos']['repo']}", f"flynnos_commit={p['flynnos']['commit']}",
             f"rust={p['flynnos']['rust']}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
