"""Load the gym cases and expand the steps they take from catalogue scenarios."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GYM = Path(__file__).resolve().parent / "gym.toml"


def steps(data, phase):
    return [s.strip() for s in data.get(phase, {}).get("steps", [])]


def load(scen_dir=None):
    scen_dir = Path(scen_dir or ROOT / "scenarios")
    with open(GYM, "rb") as fh:
        cases = tomllib.load(fh)["gym"]
    out = {}
    for c in cases:
        c = dict(c)
        if "from_scenario" in c:
            with open(scen_dir / f"{c['from_scenario']}.toml", "rb") as fh:
                sc = tomllib.load(fh)
            c["inject"] = steps(sc, "setup") + steps(sc, "inject")
            c["cleanup"] = steps(sc, "repair")
        else:
            c["inject"] = [s.strip() for s in c["inject"]]
            c["cleanup"] = [s.strip() for s in c["cleanup"]]
        for k in ("id", "title", "units", "symptoms", "health", "reference", "inject", "cleanup"):
            if k not in c:
                raise ValueError(f"gym case {c.get('id')} lacks {k}")
        if c["id"] in out:
            raise ValueError(f"duplicate gym case {c['id']}")
        out[c["id"]] = c
    return out
