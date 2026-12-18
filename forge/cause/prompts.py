"""Prompt and reading for job I."""
import json
import re

SYSTEM = "You find root causes in incidents on home servers. Reply with one JSON object and nothing else."


def messages(c):
    lines = "\n".join(f"{i + 1}. [{ln['source']}] {ln['message']}" for i, ln in enumerate(c["lines"]))
    user = (f"These log lines fired within a few minutes of each other on one machine. They are listed in no particular order. "
            f"Exactly one of them is the root cause; the others are consequences of it.\n\n{lines}\n\n"
            f'Which line is the root cause? Reply as {{"cause": <line number>}}.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse(raw, n):
    """-> the 0-based index, or None when the reply is not a single valid line number."""
    m = re.search(r"\{.*?\}", raw or "", re.S)
    if not m:
        return None
    try:
        v = json.loads(m.group(0)).get("cause")
    except (ValueError, AttributeError):
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= n:
        return None
    return v - 1
