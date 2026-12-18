"""Cascades for job I: lines that fired together, with the one cause known by construction."""
import hashlib
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
# the lowest layer first: a plain stand-in for "the dependency map says this feeds that"
LAYER = {"kmsg": 0, "udev": 0, "smart": 0, "metrics": 1, "network": 1, "packages": 1, "systemd": 2, "journal": 3,
         "docker": 4, "app": 5}


def load(path=None):
    """-> [{"id", "title", "lines": [..shuffled..], "cause": index in the shuffled lines}]"""
    out = []
    for c in json.loads(Path(path or HERE / "cascades.json").read_text(encoding="utf-8")):
        order = list(range(len(c["lines"])))
        random.Random(int(hashlib.sha256(c["id"].encode()).hexdigest()[:8], 16)).shuffle(order)
        out.append({"id": c["id"], "title": c["title"], "lines": [c["lines"][i] for i in order],
                    "cause": order.index(c["cause"])})
    return out


def layer_pick(c):
    """The line from the lowest layer; ties go to the first in the (shuffled) order."""
    return min(range(len(c["lines"])), key=lambda i: (LAYER.get(c["lines"][i]["source"], 9), i))
