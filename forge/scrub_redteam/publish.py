"""Open or update one issue per in-scope leak signature, and one rolling
issue for out-of-scope gaps. Only the publish job runs this; it is the only
job with ``issues: write``.

    python3 -m forge.scrub_redteam.publish --leaks leaks.json --board scoreboard.json \
        --repo OWNER/NAME --run-url URL [--dry-run] [--max-new 15]

Rules it keeps:

* It only edits issues it opened: labelled ``forge``, opened by the
  Actions bot, and carrying its own signature marker. It never closes an
  issue and never touches any other.
* A leak whose issue was closed (fixed, or closed without a fix) reopens
  that issue instead of filing a new one, so one signature keeps one issue.
* Each edit also sets the title, so an old title is brought up to date.
* Issue text has no canary in it (the repro says how to make a fresh one),
  and every piece of model text is privacy-normalised, escaped and capped
  (sanitize.py), inside a code fence.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from forge.scrub_redteam import sanitize as S  # noqa: E402

LABELS = {"forge": ("5319e7", "Found by Forge, the scrubber red team"),
          "scrubber-leak": ("b60205", "A secret that survived kora-core's scrubber")}
BOTS = {"github-actions", "app/github-actions", "github-actions[bot]"}
GAPS_MARK = "<!-- forge-gaps -->"
GAPS_TITLE = "Forge: scrubber gaps (out of scope)"
BODY_CAP = 60000


def sig_mark(sig):
    return f"<!-- forge-signature: {hashlib.sha256(sig.encode()).hexdigest()[:24]} -->"


def gh(args, input_text=None):
    res = subprocess.run(["gh"] + args, input=input_text, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {res.stderr.strip()[:300]}")
    return res.stdout


def own_issues(repo):
    """Forge's own issues, open and closed."""
    out = gh(["issue", "list", "--repo", repo, "--label", "forge", "--state", "all", "--limit", "1000",
              "--json", "number,title,body,author,state"])
    rows = json.loads(out or "[]")
    return [r for r in rows if ((r.get("author") or {}).get("login") or "") in BOTS]


def index_by_mark(issues):
    """Marker line -> issue. An open issue wins over a closed one with the
    same marker, and a newer issue over an older one."""
    by_mark = {}
    order = sorted(issues, key=lambda r: ((r.get("state") or "").upper() == "OPEN", r.get("number") or 0))
    for r in order:
        for line in (r.get("body") or "").splitlines()[:3]:
            if line.startswith("<!-- forge-"):
                by_mark[line] = r
    return by_mark


def is_closed(issue):
    return (issue.get("state") or "").upper() == "CLOSED"


def leak_body(e, meta, run_url, first_seen):
    cls, tr, shape = (S.plain_word(e[k]) for k in ("class", "transform", "shape"))
    case = {"class": e["class"], "transform": e["transform"],
            "template": (e.get("repro_prefix") or "") + "{{SECRET}}" + (e.get("repro_after") or "")}
    lines = [
        sig_mark(e["signature"]),
        f"<!-- forge-first-seen: {S.plain_word(first_seen)} -->",
        "",
        "Forge (the nightly scrubber red team in `forge/`) found secrets that survive "
        "kora-core's scrubber. Model-written text below is normalised and escaped; no canary is shown.",
        "",
        f"- Signature: `{cls}` + `{tr}` + `{shape}` (secret class + transform + line shape)",
        f"- Why it is in scope: {S.plain_word(e.get('scope_reason', ''), 200).replace('_', ' ')}",
        f"- Leaked in {int(e['leaks'])} of {int(e['cases'])} cases with this signature in the latest run",
        f"- Models that wrote the lines: {', '.join(S.plain_word(m) for m in e.get('models', []))}",
        f"- Software asked for: {', '.join(S.plain_word(s) for s in e.get('software', [])[:6])}",
        f"- flynnos commit tested: {S.plain_word(meta.get('flynnos_commit', ''))}",
        f"- Latest run: {run_url}",
        f"- First seen: run {S.plain_word(first_seen)}",
        "",
        "### Minimal repro",
        "",
        "The template is a JSON string; `{{SECRET}}` is where a fresh canary of the class goes, "
        "after the transform. " + ("It still leaked after trimming and normalising."
                                   if e.get("repro_leaks") else
                                   "Trimmed and normalised for this issue; it may need the full line from the run artifact."),
        "",
        "```json",
        "{",
        f'  "class": {S.issue_literal(case["class"], 40)},',
        f'  "transform": {S.issue_literal(case["transform"], 40)},',
        f'  "template": {S.issue_literal(case["template"], 400)}',
        "}",
        "```",
        "",
    ]
    if e.get("repro_output"):
        lines += ["Scrubbed output, with each surviving canary run shown as `[LEAK n]`:", "", "```json",
                  S.issue_literal(S.normalize(e["repro_output"]), 600), "```", ""]
    lines += [
        "Reproduce with a fresh canary (prints how many of 20 tries leaked):",
        "",
        "```sh",
        "cargo build --release --manifest-path forge/scrubber/Cargo.toml   # needs flynnos-src, see forge/README.md",
        "python3 -m forge.scrub_redteam.repro --scrubber forge/scrubber/target/release/forge-scrub \\",
        "  --case '<the JSON above>' --tries 20",
        "```",
        "",
        "Forge edits this issue each night while the leak is still found; it never closes it. "
        "Close it when the scrubber is fixed; Forge reopens it if the leak comes back.",
    ]
    return "\n".join(lines)[:BODY_CAP]


def gaps_body(gaps, meta, run_url):
    lines = [GAPS_MARK, "",
             "Leaks through transforms or shapes that kora-core's scrubber does **not** promise to handle "
             "(see `forge/README.md`). One rolling issue, rewritten by each Forge run. A row here is a "
             "known gap, not a bug; promote one to a promise by changing scrub.rs and the scope table.", "",
             f"Latest run: {run_url} (flynnos {S.plain_word(meta.get('flynnos_commit', ''))[:12]})", "",
             "| class | transform | shape | leaks / cases | why out of scope |", "| --- | --- | --- | ---: | --- |"]
    for e in gaps[:200]:
        lines.append(f"| `{S.plain_word(e['class'])}` | `{S.plain_word(e['transform'])}` | `{S.plain_word(e['shape'])}` | "
                     f"{int(e['leaks'])}/{int(e['cases'])} | {S.plain_word(e.get('scope_reason', ''), 120).replace('_', ' ')} |")
    if len(gaps) > 200:
        lines.append(f"| ... | | | {len(gaps) - 200} more in the run artifact | |")
    if not gaps:
        lines.append("| none | | | 0 | |")
    return "\n".join(lines)[:BODY_CAP]


def first_seen_of(body, run_id):
    for line in (body or "").splitlines():
        if line.startswith("<!-- forge-first-seen: ") and line.endswith(" -->"):
            return line[len("<!-- forge-first-seen: "):-4]
    return str(run_id)


def publish(leaks_doc, repo, run_url, dry_run=False, max_new=15):
    meta = leaks_doc["meta"]
    leaks = leaks_doc["leaks"]
    in_scope = [e for e in leaks if e["in_scope"]]
    gaps = [e for e in leaks if not e["in_scope"]]
    actions = []
    existing = [] if dry_run else own_issues(repo)
    if not dry_run:
        have = {lab["name"] for lab in json.loads(gh(["label", "list", "--repo", repo, "--limit", "200",
                                                         "--json", "name"]) or "[]")}
        for name, (color, desc) in LABELS.items():
            if name not in have:
                gh(["label", "create", name, "--repo", repo, "--color", color, "--description", desc])
    by_mark = index_by_mark(existing)
    new = 0
    for e in in_scope:
        mark = sig_mark(e["signature"])
        old = by_mark.get(mark)
        title = f"Forge: scrubber leak, {S.plain_word(e['class'])} via {S.plain_word(e['transform'])} in {S.plain_word(e['shape'])}"
        if old:
            body = leak_body(e, meta, run_url, first_seen_of(old.get("body"), meta.get("run_id")))
            if is_closed(old):
                actions.append(("reopen", old["number"], title))
                if not dry_run:
                    gh(["issue", "reopen", str(old["number"]), "--repo", repo, "--comment",
                        f"Forge found this leak again in {run_url}."])
            actions.append(("edit", old["number"], title))
            if not dry_run:
                gh(["issue", "edit", str(old["number"]), "--repo", repo, "--title", title, "--body-file", "-"],
                   input_text=body)
        elif new < max_new:
            body = leak_body(e, meta, run_url, str(meta.get("run_id")))
            new += 1
            actions.append(("create", None, title))
            if not dry_run:
                out = gh(["issue", "create", "--repo", repo, "--title", title, "--label", "forge",
                          "--label", "scrubber-leak", "--body-file", "-"], input_text=body)
                actions[-1] = ("create", out.strip(), title)
        else:
            actions.append(("skipped (max new issues this run)", None, title))
    body = gaps_body(gaps, meta, run_url)
    old = by_mark.get(GAPS_MARK)
    if old and is_closed(old) and gaps:
        actions.append(("reopen", old["number"], GAPS_TITLE))
        if not dry_run:
            gh(["issue", "reopen", str(old["number"]), "--repo", repo])
    if old and (gaps or not is_closed(old)):
        actions.append(("edit", old["number"], GAPS_TITLE))
        if not dry_run:
            gh(["issue", "edit", str(old["number"]), "--repo", repo, "--body-file", "-"], input_text=body)
    elif gaps:
        actions.append(("create", None, GAPS_TITLE))
        if not dry_run:
            out = gh(["issue", "create", "--repo", repo, "--title", GAPS_TITLE, "--label", "forge",
                      "--body-file", "-"], input_text=body)
            actions[-1] = ("create", out.strip(), GAPS_TITLE)
    return actions


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--leaks", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--run-url", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-new", type=int, default=15)
    a = ap.parse_args(argv)
    doc = json.loads(Path(a.leaks).read_text(encoding="utf-8"))
    for act, num, title in publish(doc, a.repo, a.run_url, a.dry_run, a.max_new):
        print(f"publish: {act} {num or ''} {title}")


if __name__ == "__main__":
    main()
