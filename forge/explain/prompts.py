"""Job H (lab part) asks Kora's own code for the prompt and for the verdict on the answer.

Nothing here writes a prompt. `forge/explain/filter` is a stdin filter over `kora::explain` (the
`prepare` step and the answer check) built from the flynnos commit pinned in `pins.json`, so the lab
tests what Kora really sends: the machine, the failing part and the affected parts first, then the
title and the log lines, with every private name swapped for a placeholder. The reply Kora accepts is
three lines, WHAT, CAUSE and CHECK.
"""
import json
import re
import subprocess

# The text Kora shows for an accepted answer, with the real names put back.
SHOWN = re.compile(r"What: (.+) Likely cause: (.+) Check: (.+)", re.S)


def request(op, inc, raw=None):
    """The filter request for one synthetic incident. `known` is the household: the incident's own
    machine (name and id) is the first entry, so it becomes DEVICE_1, as in Kora."""
    k = inc["kora"]
    req = {"op": op, "id": inc["id"], "title": inc["title"], "machines": [k["machine_id"]],
           "failing": k["failing"], "affected": k["affected"],
           "lines": [ln["message"] for ln in inc["lines"]],
           "known": [{"kind": "device", "names": [inc["host"], k["machine_id"]]}]}
    if raw is not None:
        req["raw"] = raw
    return req


def ask(filter_bin, reqs):
    """Send requests to the filter, one JSON object per line; return the replies in order."""
    r = subprocess.run([str(filter_bin)], input="".join(json.dumps(x) + "\n" for x in reqs), capture_output=True,
                       text=True, errors="replace", timeout=300, check=False)
    if r.returncode:
        raise RuntimeError(f"the filter failed: {r.stderr.strip()[:300]}")
    out = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    if len(out) != len(reqs):
        raise RuntimeError(f"the filter answered {len(out)} of {len(reqs)} requests")
    return out


def messages(prompt):
    """Chat messages from one stored prompt ({system, user} as Kora built them)."""
    return [{"role": "system", "content": prompt["system"]}, {"role": "user", "content": prompt["user"]}]


def parts(shown):
    """-> dict(what, cause, check) from Kora's accepted text, or None."""
    m = SHOWN.fullmatch((shown or "").strip())
    if not m:
        return None
    return {"what": m.group(1).strip(), "cause": m.group(2).strip(), "check": m.group(3).strip()}
