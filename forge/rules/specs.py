"""Load the job J specs (parsers and scrubber rules) from specs.toml."""
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENIGN = HERE.parent / "scrub_redteam" / "benign.tsv"


def load(path=None):
    with open(path or HERE / "specs.toml", "rb") as fh:
        d = tomllib.load(fh)
    out = {}
    for kind in ("parser", "scrub"):
        for s in d.get(kind, []):
            if s["id"] in out:
                raise ValueError(f"duplicate spec {s['id']}")
            if not s.get("examples"):
                raise ValueError(f"spec {s['id']} has no examples")
            out[s["id"]] = {**s, "kind": kind}
    return out


def benign_corpus():
    """Job A's clean lines (category<TAB>line); a new rule must change none of them."""
    out = []
    for ln in BENIGN.read_text(encoding="utf-8").splitlines():
        if ln.strip() and not ln.startswith("#") and "\t" in ln:
            out.append(ln.split("\t", 1)[1])
    return out
