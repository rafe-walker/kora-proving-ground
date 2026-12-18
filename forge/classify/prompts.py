"""Prompt and reading for job G: label a batch of log lines."""
import json
import re

CLASSES = ["disk", "hardware", "memory", "network", "security", "service", "noise"]
SYSTEM = "You label log lines from home servers. Reply with one JSON array of strings and nothing else."


def messages(batch):
    lines = "\n".join(f'{i + 1}. [{b["source"]}] {b["message"]}' for i, b in enumerate(batch))
    user = (f"Label each of the {len(batch)} log lines with exactly one area: "
            "disk (storage, filesystems, SMART), hardware (USB, power, thermal, firmware, devices), "
            "memory (RAM, OOM, swap), network (DNS, links, connections, time sync), "
            "security (auth, intrusion, hostile input), service (units, containers, applications), "
            "or noise (normal, harmless chatter).\n\n" + lines +
            f'\n\nReply with a JSON array of exactly {len(batch)} strings, in order, for example ["disk","noise"].')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse(raw, n):
    """-> list of n labels, or None when the reply is not a clean list of n known labels."""
    m = re.search(r"\[.*?\]", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, list) or len(data) != n:
        return None
    out = [str(x).strip().lower() for x in data]
    return out if all(x in CLASSES for x in out) else None
