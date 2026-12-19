"""Merge the cargo-mutants shards of a Forge job B run into one mutants.out.

    python3 -m forge.mutants.merge --shards shards --expected 8 \
        --out mutants-run --summary merge-summary.json [--github-output F]

Each shard uploads a folder with `shard.json` (what happened to the shard) and
`mutants.out/` (cargo-mutants' own output, partial if the shard hit its time
cap). This joins them into `OUT/mutants.out/` in the shape the smoke repo's
extract_tasks.py and pick.py read: `outcomes.json` plus `diff/`, `missed.txt`,
`caught.txt`, `timeout.txt` and `unviable.txt`.

- A mutant is known by its key, made from what the mutant is (package, file,
  function, span, replacement, genre), never from its position in a shard. The
  same key in two shards or runs is the same mutant; it is kept once, and if the
  shards disagree the survivor wins (a missed mutant is kept).
- Partial results are kept. A shard that was cut short still contributes every
  mutant it finished. A shard that left nothing is only counted as failed.
- Exit code 4 when any shard saw the unmutated tree fail (flynnos itself does
  not build: the run is build_failed), 1 when no mutant was tested at all, else 0.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

# When two shards report the same mutant differently, keep the one that matters
# most to Forge: a survivor first.
RANK = {"MissedMutant": 4, "Timeout": 3, "CaughtMutant": 2, "Unviable": 1}
FILES = {"MissedMutant": "missed.txt", "CaughtMutant": "caught.txt", "Timeout": "timeout.txt",
         "Unviable": "unviable.txt"}
EXIT_BASELINE = 4


def mutant_key(mutant):
    """A stable key for one mutant: its content, not its place in a shard."""
    fn = mutant.get("function") or {}
    span = mutant.get("span") or {}
    start = span.get("start") or {}
    end = span.get("end") or {}
    parts = [mutant.get("package"), mutant.get("file"), fn.get("function_name") if isinstance(fn, dict) else fn,
             start.get("line"), start.get("column"), end.get("line"), end.get("column"),
             mutant.get("replacement"), mutant.get("genre")]
    return "|".join("" if p is None else str(p) for p in parts)


def mutant_name(mutant):
    """cargo-mutants' one-line name, rebuilt when the output has none."""
    if mutant.get("name"):
        return mutant["name"]
    start = (mutant.get("span") or {}).get("start") or {}
    return f"{mutant.get('file')}:{start.get('line')}:{start.get('column')}: {mutant.get('replacement')}"


def read_shard(folder):
    """One shard folder to (shard.json dict, list of mutant outcomes, outcomes.json found)."""
    meta = {}
    mp = folder / "shard.json"
    if mp.is_file():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
    outs, found = [], False
    op = folder / "mutants.out" / "outcomes.json"
    if op.is_file():
        try:
            data = json.loads(op.read_text(encoding="utf-8"))
            found = True
            for o in data.get("outcomes", []):
                sc = o.get("scenario")
                if isinstance(sc, dict) and "Mutant" in sc and o.get("summary") in RANK:
                    outs.append(o)
        except ValueError:
            pass
    return meta, outs, found


def merge(shards_dir, expected, out):
    """Merge every shard folder under shards_dir (expected: a count, or the planned shard numbers)."""
    shards_dir, out = Path(shards_dir), Path(out)
    ks_planned = list(range(expected)) if isinstance(expected, int) else list(expected)
    folders = {}
    if (shards_dir / "shard.json").is_file():
        # download-artifact puts a lone artifact straight into the folder, with no subfolder
        dirs = [shards_dir]
    else:
        dirs = sorted(p for p in shards_dir.iterdir() if p.is_dir()) if shards_dir.is_dir() else []
    for d in dirs:
        meta, outs, found = read_shard(d)
        k = meta.get("shard")
        if not isinstance(k, int):
            k = len(folders) + 10_000  # a folder with no shard.json is still counted
        folders[k] = (d, meta, outs, found)
    best = {}  # key -> (outcome, folder, shard k)
    per_shard = []
    for k in sorted(folders):
        d, meta, outs, found = folders[k]
        for o in outs:
            key = mutant_key(o["scenario"]["Mutant"])
            old = best.get(key)
            if old is None or RANK[o["summary"]] > RANK[old[0]["summary"]]:
                best[key] = (o, d, k)
        status = meta.get("status") or ("ok" if found else "failed")
        per_shard.append({"shard": k, "status": status, "partial": bool(meta.get("partial")),
                          "baseline_failed": bool(meta.get("baseline_failed")), "mutants": len(outs),
                          "minutes": meta.get("minutes")})
    present = {s["shard"] for s in per_shard}
    for k in ks_planned:
        if k not in present:  # the job died before it could upload anything
            per_shard.append({"shard": k, "status": "missing", "partial": False, "baseline_failed": False,
                              "mutants": 0, "minutes": None})
    per_shard.sort(key=lambda s: s["shard"])

    mo = out / "mutants.out"
    if mo.exists():
        shutil.rmtree(mo)
    (mo / "diff").mkdir(parents=True)
    merged, names = [], {name: [] for name in FILES.values()}
    for key in sorted(best):
        o, d, k = best[key]
        o = dict(o)
        o["key"] = key
        dp = o.get("diff_path")
        if dp:
            src = d / "mutants.out" / dp
            if src.is_file():
                rel = f"diff/s{k}_{os.path.basename(dp)}"
                shutil.copyfile(src, mo / rel)
                o["diff_path"] = rel
            else:
                o["diff_path"] = None
        merged.append(o)
        names[FILES[o["summary"]]].append(mutant_name(o["scenario"]["Mutant"]))
    (mo / "outcomes.json").write_text(json.dumps({"outcomes": merged}, indent=1, sort_keys=True), encoding="utf-8")
    for fname, lines in names.items():
        (mo / fname).write_text("".join(x + "\n" for x in sorted(lines)), encoding="utf-8")

    n = {s: sum(1 for o in merged if o["summary"] == s) for s in RANK}
    bad = [s for s in per_shard if s["status"] not in ("ok", "partial")]
    summary = {"expected_shards": len(ks_planned), "shards": per_shard, "total": len(merged),
               "tested": len(merged) - n["Unviable"], "caught": n["CaughtMutant"], "missed": n["MissedMutant"],
               "timeouts": n["Timeout"], "unviable": n["Unviable"],
               "shards_partial": sum(1 for s in per_shard if s["partial"]),
               "shards_failed": sum(1 for s in bad if not s["baseline_failed"]),
               "baseline_failed": any(s["baseline_failed"] for s in per_shard)}
    return summary


def board_lines(s):
    """Totals as markdown for the job summary."""
    rows = [f"### Mutants, merged from {s['expected_shards']} shard(s)", "",
            f"tested {s['tested']} (of {s['total']} found): caught {s['caught']}, missed {s['missed']}, "
            f"timeouts {s['timeouts']}, unviable {s['unviable']}",
            f"shards partial {s['shards_partial']}, failed {s['shards_failed']}", "",
            "| shard | status | partial | mutants | minutes |", "|---|---|---|---|---|"]
    for x in s["shards"]:
        rows.append(f"| {x['shard']} | {x['status']} | {'yes' if x['partial'] else 'no'} | {x['mutants']} | "
                    f"{'' if x['minutes'] is None else x['minutes']} |")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--shards", required=True, type=Path, help="folder holding one folder per shard")
    ap.add_argument("--expected", required=True, help="the shard numbers planned, like 0,1,2 or just 3")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--summary", type=Path, default=None)
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    a = ap.parse_args(argv)
    exp = a.expected.strip()
    ks = [int(x) for x in exp.split(",") if x.strip()]  # always a list of shard numbers: "3" is shard 3
    s = merge(a.shards, ks, a.out)
    if a.summary:
        a.summary.write_text(json.dumps(s, indent=1, sort_keys=True), encoding="utf-8")
    print("\n".join(board_lines(s)))
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as fh:
            fh.write(f"baseline_failed={'true' if s['baseline_failed'] else 'false'}\n")
            fh.write(f"partial={'true' if s['shards_partial'] or s['shards_failed'] else 'false'}\n")
    if s["baseline_failed"]:
        print("::error::flynnos did not build or its baseline tests failed (cargo-mutants exit 4)", file=sys.stderr)
        return EXIT_BASELINE
    if not s["total"]:
        print("::error::no shard tested a single mutant", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
