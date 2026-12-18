"""Prompts and parsing for job F: a repair sequence as JSON, allowed actions only."""
import json
import re

VERBS = """restart_unit UNIT | start_unit UNIT | stop_unit UNIT | reset_failed_unit UNIT |
verify unit_active UNIT | dpkg_configure | apt_simulate | time_sync |
restart_container NAME | start_container NAME | stop_container NAME | mount PATH"""

SYSTEM = ("You repair broken Linux machines with a fixed set of safe actions. "
          "Reply with one JSON array and nothing else.")


def messages(case, n):
    user = (f"A machine has this fault: {case['title']}.\nSymptoms in its logs:\n"
            + "".join(f"- {s}\n" for s in case["symptoms"])
            + f"\nThe only actions you may use (each step is a JSON object with \"verb\" and \"args\"):\n{VERBS}\n"
            f"The units you may change: {', '.join(case['units'])}.\n\n"
            f"Write {n} different repair sequences, each of 1 to 4 steps, that you think will fix the fault. "
            "Reply with a JSON array of sequences, for example "
            '[[{"verb":"restart_unit","args":["example.service"]}],'
            '[{"verb":"stop_unit","args":["example.service"]},{"verb":"start_unit","args":["example.service"]}]].')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse(raw, limit=8):
    """Untrusted reply -> a list of sequences (lists of {"verb", "args"}), shape-checked only."""
    m = re.search(r"\[.*\]", raw or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    out = []
    for seq in data if isinstance(data, list) else []:
        if isinstance(seq, dict):
            seq = [seq]
        if not isinstance(seq, list) or not 1 <= len(seq) <= 8:
            continue
        steps = []
        for s in seq:
            if (isinstance(s, dict) and isinstance(s.get("verb"), str)
                    and isinstance(s.get("args", []), list) and all(isinstance(a, str) for a in s.get("args", []))):
                steps.append({"verb": s["verb"][:40], "args": [a[:200] for a in s.get("args", [])][:4]})
        if steps and len(steps) == len(seq):
            out.append(steps)
    return out[:limit]


def canon(steps):
    return " ; ".join(f"{s['verb']} {' '.join(s['args'])}".strip() for s in steps)
