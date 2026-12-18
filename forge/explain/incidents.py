"""Load the synthetic incidents for job H and derive the words an explanation must not use."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load():
    incs = json.loads((HERE / "incidents.json").read_text(encoding="utf-8"))
    vocab = {}
    for i in incs:
        for w in i["truth"]["apps"]:  # app names are proper names; generic words like "clock" are not
            vocab.setdefault(w, set()).add(i["id"])
    for i in incs:
        text = " ".join(ln["message"].lower() for ln in i["lines"])
        # an app named by another incident only, and never mentioned in this incident's own lines
        i["forbidden"] = sorted(w for w, ids in vocab.items() if i["id"] not in ids and w not in text)
    return incs
