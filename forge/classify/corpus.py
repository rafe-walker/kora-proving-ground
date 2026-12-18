"""Lines for job G: the detection lines of every Proving Ground scenario, with the truth label
(its category, or `noise` when the scenario expects no playbook), plus unlabelled fault lines
from kora-core's own tests."""
import hashlib
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINS = json.loads((Path(__file__).resolve().parent / "pins.json").read_text(encoding="utf-8"))
SOURCES = {"journal": "journal", "kernel": "kmsg", "kmsg": "kmsg", "docker": "docker", "file": "app",
           "metrics": "metrics", "udev": "udev", "systemd": "systemd", "smart": "smart", "network": "network"}
SEED = re.compile(r'ev\(\s*Source::(\w+)\s*,\s*"((?:[^"\\]|\\.)*)"')


def split_of(line_id, test_share):
    """Deterministic split: the same line always lands on the same side."""
    h = int(hashlib.sha256(line_id.encode()).hexdigest()[:8], 16) % 1000
    return "test" if h < test_share * 1000 else "train"


def scenario_lines(scen_dir=None, pins=PINS):
    out = []
    for p in sorted(Path(scen_dir or ROOT / "scenarios").glob("*.toml")):
        with open(p, "rb") as fh:
            d = tomllib.load(fh)
        exp = d.get("expected", {})
        truth = "noise" if exp.get("playbook", "none") == "none" else pins["categories"].get(d.get("category", ""))
        if not truth:
            continue
        for i, det in enumerate(exp.get("detection", [])):
            src = SOURCES.get(det.get("source", ""))
            msg = (det.get("template_hint") or "").strip()
            if src and len(msg) >= 8:
                lid = f"{p.stem}#{i}"
                out.append({"id": lid, "source": src, "message": msg, "truth": truth,
                            "split": split_of(lid, pins["test_share"])})
    return out


def seed_lines(text):
    """Unlabelled lines from kora-core's tests/playbooks.rs."""
    out, seen = [], set()
    for i, (src, msg) in enumerate(SEED.findall(text)):
        msg = msg.replace('\\"', '"').replace("\\\\", "\\")
        key = (src.lower(), msg)
        if key in seen or len(msg) < 8:
            continue
        seen.add(key)
        out.append({"id": f"seed#{len(out)}", "source": src.lower(), "message": msg, "truth": None, "split": "unlabelled"})
    return out
