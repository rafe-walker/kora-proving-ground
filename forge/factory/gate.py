"""Decide whether one harness run should turn its job red (job C only).

    python3 -m forge.factory.gate --bundle bundle/fg-x --rc 1

A model-written scenario can be broken itself: its inject or repair step fails
(for example `cp /etc/localtime` where the file does not exist). The harness
records that as status inject_failed or repair_failed and exits non-zero. That
is the scenario being refused, not a miss by Kora, so the job stays green and
the verdict stage rejects the scenario with the reason.

Everything else stays red: a harness that could not do its job (setup_failed,
harness_error, collect_failed, scrub_failed, time_limit), a non-zero exit with
no bundle, or a non-zero exit whose status says ok.
"""
import argparse
import json
import sys
from pathlib import Path

# The scenario's own steps failed. The only statuses the factory treats as data.
SCENARIO_FAULTS = ("inject_failed", "repair_failed")


def status_of(bundle):
    """The harness status recorded in bundle/truth.json, or None when unreadable."""
    try:
        truth = json.loads((Path(bundle) / "truth.json").read_text(encoding="utf-8"))
        return truth.get("result", {}).get("status")
    except (OSError, ValueError, AttributeError):
        return None


def decide(rc, status):
    """(exit code, message). Exit 0 only for a clean run or a scenario's own fault."""
    if rc == 0:
        return 0, "harness finished cleanly"
    if status in SCENARIO_FAULTS:
        return 0, f"scenario fault ({status}): the scenario is rejected, the run stays green"
    return 1, f"harness failed with status {status or 'unknown'} (exit {rc}): not a scenario fault, the run fails"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--rc", required=True, type=int)
    a = ap.parse_args(argv)
    code, msg = decide(a.rc, status_of(a.bundle))
    print(("::notice::" if code == 0 and a.rc else "::error::" if code else "") + f"gate: {msg}")
    return code


if __name__ == "__main__":
    sys.exit(main())
