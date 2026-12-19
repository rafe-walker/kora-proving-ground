"""Build Kora's prompt for every synthetic incident, and prove the filter works first.

    python3 -m forge.explain.prep --filter forge-explain --out prep-out

Writes prompts.json (one {incident, system, user} per incident). Stops if the filter does not take a
good answer, refuses a bad one, or leaves a real name in a prompt.
"""
import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.explain import incidents as I  # noqa: E402
from forge.explain import prompts as P  # noqa: E402

def good_answer(inc):
    """A short answer that names the failing part, as Kora's MissingPart check now requires."""
    part = plain(inc["kora"]["failing"])
    return f"WHAT: DEVICE_1 had a problem with {part}.\nCAUSE: The cable may have come loose.\nCHECK: Look at the cable on DEVICE_1."


def plain(name):
    return " ".join(name.replace("_", " ").replace("-", " ").split())


def build(incs, filter_bin):
    """-> list of {incident, system, user}. Raises if a prompt is not as Kora should build it."""
    replies = P.ask(filter_bin, [P.request("prompt", i) for i in incs])
    out = []
    for inc, r in zip(incs, replies):
        if not r.get("ok"):
            raise RuntimeError(f"{inc['id']}: Kora refused to build a prompt: {r}")
        user = r["user"]
        k = inc["kora"]
        for want in (f"| machine: DEVICE_1\n", f"| failing part: {plain(k['failing'])}\n"):
            if want not in user:
                raise RuntimeError(f"{inc['id']}: the prompt lacks {want.strip()!r}")
        for private in (inc["host"], k["machine_id"]):
            if private in r["system"] or private in user:
                raise RuntimeError(f"{inc['id']}: {private!r} was left in the prompt")
        out.append({"incident": inc["id"], "system": r["system"], "user": user})
    return out


def selfcheck(incs, filter_bin):
    inc = incs[0]
    good, bad = P.ask(filter_bin, [P.request("finish", inc, good_answer(inc)), P.request("finish", inc, "not the format")])
    if not good.get("ok") or "What:" not in good.get("text", ""):
        raise RuntimeError(f"the filter did not take a good answer: {good}")
    if bad.get("ok"):
        raise RuntimeError("the filter took an answer that is not in the format")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--filter", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    incs = I.load()
    selfcheck(incs, a.filter)
    prompts = build(incs, a.filter)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "prompts.json").write_text(json.dumps(prompts, indent=1), encoding="utf-8")
    print(f"{len(prompts)} prompts built by Kora's own code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
