"""Stage one of job G: the lines to label.

    python3 -m forge.classify.prep --playbooks-rs flynnos-src/crates/kora-core/tests/playbooks.rs --limit 0 --out prep-out
"""
import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.classify import corpus as C  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--playbooks-rs", type=Path)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    lines = C.scenario_lines()
    if a.limit:
        # keep the split balanced and every class present: take every k-th line
        step = max(1, len(lines) // a.limit)
        lines = lines[::step][: a.limit]
    if a.playbooks_rs and a.playbooks_rs.is_file():
        lines += C.seed_lines(a.playbooks_rs.read_text(encoding="utf-8"))
    a.out.mkdir(parents=True, exist_ok=True)
    with open(a.out / "lines.jsonl", "w", encoding="utf-8") as f:
        for ln in lines:
            f.write(json.dumps(ln) + "\n")
    by = {}
    for ln in lines:
        by[ln["split"]] = by.get(ln["split"], 0) + 1
    print(f"prep: {len(lines)} lines {by}")
    if not by.get("test") or not by.get("train"):
        raise SystemExit("need both train and test lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
