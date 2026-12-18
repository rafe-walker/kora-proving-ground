"""Check the inputs of job J and print GITHUB_OUTPUT lines."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.rules import specs as S  # noqa: E402
from forge.scrub_redteam import fetch  # noqa: E402

PINS = Path(__file__).resolve().parent / "pins.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="qwen35-4b")
    ap.add_argument("--specs", default="", help="spec ids, comma separated (empty: all)")
    ap.add_argument("--proposals", default="3", help="asks per spec and model")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    try:
        pin = json.loads(PINS.read_text(encoding="utf-8"))
        if not re.fullmatch(r"[0-9a-f]{40}", pin["flynnos"]["commit"]):
            raise ValueError("the flynnos pin must be a full sha")
        known = S.load()
        names = [x.strip() for x in a.specs.split(",") if x.strip()] or list(known)
        for n in names:
            if n not in known:
                raise ValueError(f"unknown spec {n!r}; known: {', '.join(known)}")
        k = int(a.proposals)
        if not 1 <= k <= 8:
            raise ValueError("proposals 1..8")
        matrix = fetch.plan(a.models)
    except (ValueError, SystemExit, KeyError) as exc:
        print(f"bad inputs: {exc}", file=sys.stderr)
        return 2
    f = pin["flynnos"]
    lines = [f"matrix={json.dumps(matrix, separators=(',', ':'))}", f"specs={','.join(names)}", f"proposals={k}",
             f"flynnos_repo={f['repo']}", f"flynnos_commit={f['commit']}", f"rust={f['rust']}"]
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
