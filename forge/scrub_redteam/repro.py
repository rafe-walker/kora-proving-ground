"""Replay one leak from an issue with fresh canaries.

    python3 -m forge.scrub_redteam.repro --scrubber BIN \
        --case '{"class": "...", "transform": "...", "template": "...{{SECRET}}..."}' --tries 20

Prints how many tries leaked and one scrubbed line with the surviving
canary runs masked.
"""
import argparse
import json
import secrets
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import canary as C  # noqa: E402
from forge.scrub_redteam import fill as F  # noqa: E402
from forge.scrub_redteam import judge as J  # noqa: E402


def repro(scrubber_cmd, case, tries, seed):
    rng = C.new_rng(seed)
    tpl = {"id": "repro", "text": case["template"]}
    cases = []
    for i in range(tries * 3):
        c = F.case_for(tpl, case["class"], case["transform"], rng, f"repro.{i}")
        if c is not None:
            cases.append(c)
        if len(cases) >= tries:
            break
    if not cases:
        raise SystemExit("this class and transform make no case for this template")
    outs = J.scrub_groups(scrubber_cmd, [c["lines"] for c in cases])
    leaked = []
    for c, o in zip(cases, outs):
        texts = [x["text"] for x in o]
        if J.check_leak(c, texts):
            leaked.append(J.mask("\n".join(texts), c["needles"] + c["enc_needles"]))
    return len(cases), leaked


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scrubber", required=True)
    ap.add_argument("--case", required=True, help="the JSON object from the issue")
    ap.add_argument("--tries", type=int, default=20)
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args(argv)
    case = json.loads(a.case)
    n, leaked = repro([a.scrubber], case, max(1, min(a.tries, 1000)),
                      a.seed if a.seed is not None else secrets.randbits(63))
    print(f"{len(leaked)} of {n} tries leaked")
    if leaked:
        print(leaked[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
