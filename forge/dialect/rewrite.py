"""Prompts and cleaning for job D: rewrites of a known fault line."""
import json
import re
from pathlib import Path

SYSTEM = ("You know how Linux software words its log messages across versions and distributions. "
          "Reply with the rewritten log messages only, one per line, with no numbering and no commentary.")

ANCHOR = re.compile(r"[A-Za-z0-9_./:#-]*\d[A-Za-z0-9_./:#-]*|/[\w.-]{2,}(?:/[\w.-]+)*")
CONTEXT = json.loads((Path(__file__).resolve().parent / "context.json").read_text(encoding="utf-8"))["playbooks"]
BULLET = re.compile(r"^\s*(?:[-*>]+|\d+[.)])\s*")


def messages(seed, style, n):
    user = (f"This log message from the source '{seed['source']}' reports a fault:\n\n{seed['message']}\n\n"
            f"Write {n} different versions of the SAME fault line. Style: {style}.\n"
            "Keep the same fault and the same facts (device names, numbers, paths). Do not add other faults. "
            "Do not repeat the original line. One line per version.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def anchors(message):
    return sorted(set(ANCHOR.findall(message)))


def norm(s):
    return re.sub(r"\s+", " ", s.strip().lower())


def clean(raw, seed, limit=400):
    """Untrusted reply -> a list of candidate rewrites (strings, not yet judged)."""
    out = []
    for line in (raw or "").splitlines():
        t = BULLET.sub("", line).strip().strip("`").strip()
        if len(t) >= 8 and len(t) <= limit and "\x00" not in t and norm(t) != norm(seed["message"]):
            out.append(t)
    return list(dict.fromkeys(out))


def keeps_facts(rewrite, seed, share=0.5):
    """Fidelity gate: the rewrite must keep at least half of the original's
    numbers, device names and paths, so it still reports the same fault."""
    a = anchors(seed["message"])
    if not a:
        return True
    kept = sum(1 for x in a if x in rewrite)
    return kept >= max(1, int(len(a) * share + 0.999))


def keeps_context(rewrite, playbook):
    """Context gate: a rewrite of a playbook that has context words must still
    carry at least one of them (case-insensitive), otherwise it is no longer a
    fault of that tool (a bare "application crashed" is not an OpenRC fault)
    and must not count as a miss. Playbooks without an entry are not gated."""
    words = CONTEXT.get(playbook)
    if not words:
        return True
    low = rewrite.lower()
    return any(w.lower() in low for w in words)
