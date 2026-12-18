"""The replay corpus: the detection lines every Proving Ground scenario expects.

Each scenario lists the log lines it should produce (`expected.detection`, with
a source and a `template_hint`) and the playbook it expects (`none` for noise).
Those lines are the corpus. They are fragments rather than whole messages, so
this is a screen, not a replay of real bundles; the README says so.
"""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# scenario source names -> kora-core source names
SOURCES = {"journal": "journal", "kernel": "kmsg", "kmsg": "kmsg", "docker": "docker", "file": "app",
           "metrics": "metrics", "udev": "udev", "systemd": "systemd", "smart": "smart", "network": "network"}


def load(scen_dir=None):
    """-> list of {"sid", "title", "playbook", "lines": [{"id", "source", "message"}]}"""
    out = []
    for p in sorted(Path(scen_dir or ROOT / "scenarios").glob("*.toml")):
        with open(p, "rb") as fh:
            d = tomllib.load(fh)
        exp = d.get("expected", {})
        lines = []
        for i, det in enumerate(exp.get("detection", [])):
            src = SOURCES.get(det.get("source", ""))
            hint = (det.get("template_hint") or "").strip()
            if src and len(hint) >= 8:
                lines.append({"id": f"{p.stem}#{i}", "source": src, "message": hint})
        out.append({"sid": p.stem, "title": d.get("title", p.stem), "playbook": exp.get("playbook", "none"),
                    "lines": lines})
    return out


def all_lines(corpus):
    return [ln for s in corpus for ln in s["lines"]]


def uncaught(corpus, baseline):
    """Scenarios that expect a playbook, have lines, and whose lines no starter playbook matches.
    `baseline` maps line id -> list of playbook ids matched by the starter pack."""
    out = []
    for s in corpus:
        if s["playbook"] == "none" or not s["lines"]:
            continue
        if any(baseline.get(ln["id"]) for ln in s["lines"]):
            continue
        out.append(s)
    return out
