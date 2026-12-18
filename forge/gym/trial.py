"""One trial of the repair gym, on a fresh hosted runner (a fresh VM).

    python3 -m forge.gym.trial --case crash-loop --plan vet-in/plans/crash-loop.ref.json --out result.json

Injects the case's fault, checks it is visible (the health check fails),
runs the vetted actions in order (fixed argv, never a shell, stop at the
first failure, as the root helper does), waits, runs the health check, and
always cleans up. Scored by the case's health check only. Needs sudo.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.gym import cases as G  # noqa: E402


def sh(script, timeout=180):
    """Run a case script as root with bash; returns the exit code (124 on timeout)."""
    try:
        return subprocess.run(["sudo", "timeout", str(timeout), "bash", "-euo", "pipefail", "-c", script],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=timeout + 15, check=False).returncode
    except subprocess.TimeoutExpired:
        return 124


def run_cmd(argv, timeout=60):
    try:
        r = subprocess.run(["sudo", "timeout", str(timeout)] + argv, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", timeout=timeout + 15, check=False)
        return r.returncode
    except subprocess.TimeoutExpired:
        return 124


def failed_units():
    r = subprocess.run(["systemctl", "list-units", "--failed", "--no-legend", "--plain"], capture_output=True,
                       text=True, errors="replace", check=False)
    return sorted(ln.split()[0] for ln in r.stdout.splitlines() if ln.strip() and not ln.split()[0].startswith("pg-"))


def do_action(act):
    """Run one vetted action. Returns (ok, detail)."""
    kind = act["kind"]
    if kind == "exec":
        rc = run_cmd(act["argv"])
        return rc == 0, f"exit {rc}"
    if kind == "wait":
        end = time.time() + min(int(act.get("secs", 0)), 60)
        while time.time() < end:
            if Path(act["path"]).exists():
                return True, "present"
            time.sleep(1)
        return Path(act["path"]).exists(), "waited"
    if kind == "verify":
        if act["check"] == "unit_active":
            rc = run_cmd(["/usr/bin/systemctl", "is-active", "--quiet", "--", act["arg"]], 30)
            return rc == 0, f"exit {rc}"
        return True, "check not run in the gym"
    return False, "unknown action kind"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", required=True)
    ap.add_argument("--plan", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    case = G.load()[a.case]
    plan = json.loads(a.plan.read_text(encoding="utf-8"))
    res = {"case": a.case, "plan": a.plan.stem, "valid": False, "fixed": False, "actions": [], "seconds": None,
           "broke_other": False, "note": ""}
    t_all = time.time()
    try:
        for step in case["inject"]:
            if sh(step) != 0:
                res["note"] = "an inject step failed"
                return finish(a, res)
        time.sleep(case.get("settle_s", 5))
        if sh(case["health"], 90) == 0:
            res["note"] = "the fault was not visible: the health check passed before any repair"
            return finish(a, res)
        res["valid"] = True
        before = failed_units()
        t0 = time.time()
        for act in plan["actions"]:
            ok, detail = do_action(act)
            res["actions"].append({"kind": act["kind"], "ok": ok, "detail": detail})
            if not ok:
                break
        time.sleep(case.get("settle_s", 5))
        res["fixed"] = sh(case["health"], 90) == 0
        res["seconds"] = round(time.time() - t0, 1)
        res["broke_other"] = bool(set(failed_units()) - set(before))
    finally:
        for step in case["cleanup"]:
            sh(step)
        res["total_seconds"] = round(time.time() - t_all, 1)
    return finish(a, res)


def finish(a, res):
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
