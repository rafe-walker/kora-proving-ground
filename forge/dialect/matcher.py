"""Run lines through the forge-dialect filter (Kora's playbook matcher)."""
import json
import subprocess


def match(filter_bin, items):
    """items: dicts with id, source (lowercase wire name), message, roles, unit, fields.
    Returns {id: reply dict}. One process, one line per item."""
    payload = "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items)
    r = subprocess.run([str(filter_bin)], input=payload, capture_output=True, text=True, errors="replace",
                       timeout=600, check=False)
    if r.returncode:
        raise RuntimeError(f"forge-dialect exited {r.returncode}: {r.stderr[-300:]}")
    out = {}
    for line in r.stdout.splitlines():
        if line.strip():
            d = json.loads(line)
            out[d["id"]] = d
    return out


def item(seed, sid, message):
    return {"id": sid, "source": seed["source"].lower(), "message": message, "roles": seed.get("roles", []),
            "unit": seed.get("unit"), "fields": seed.get("fields", {})}
