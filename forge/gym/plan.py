"""Check the inputs of job F and print GITHUB_OUTPUT lines."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.gym import cases as G  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402

PINS = Path(__file__).resolve().parent / "pins.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--cases", default="")
    ap.add_argument("--sequences", default="3", help="sequences asked of each model per case")
    ap.add_argument("--trials", default="1", help="fresh-VM trials per sequence")
    ap.add_argument("--max-trials", default="12")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        pin = json.loads(PINS.read_text(encoding="utf-8"))["flynnos"]
        if not re.fullmatch(r"[0-9a-f]{40}", pin["commit"]):
            raise ValueError("the flynnos pin must be a full sha")
        known = G.load()
        names = [c.strip() for c in a.cases.split(",") if c.strip()] or list(known)
        for n in names:
            if n not in known:
                raise ValueError(f"unknown case {n!r}; known: {', '.join(known)}")
        seqs, trials, cap = int(a.sequences), int(a.trials), int(a.max_trials)
        if not (1 <= seqs <= 8 and 1 <= trials <= 5 and 1 <= cap <= 40):
            raise ValueError("sequences 1..8, trials 1..5, max_trials 1..40")
        matrix = fetch.plan(a.models)
    except (ValueError, SystemExit, KeyError) as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    lines = [f"matrix={json.dumps(matrix, separators=(',', ':'))}", f"cases={','.join(names)}", f"sequences={seqs}",
             f"trials={trials}", f"max_trials={cap}", f"flynnos_repo={pin['repo']}",
             f"flynnos_commit={pin['commit']}", f"rust={pin['rust']}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
