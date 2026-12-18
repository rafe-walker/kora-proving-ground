"""Prompts and reading for job J. A reply is only ever a regex and a replacement as text."""
import json
import re

SYSTEM = "You write regular expressions for log processing. Reply with one JSON object and nothing else."
SYNTAX = ("Rust regex syntax (no look-around, no backreferences); named groups are written (?P<name>...); "
          "keep the pattern short and anchored where it helps")


def messages(spec):
    ex = "\n".join(f"- {e['line']}" + (f"   -> {json.dumps(e['expect'])}" if "expect" in e else f"   (hide: {e['secret']})")
                   for e in spec["examples"])
    if spec["kind"] == "parser":
        user = (f"Write one regex for this log format: {spec['about']}.\nIt needs named groups: {', '.join(spec['groups'])}.\n"
                f"Examples, with the group values wanted:\n{ex}\n\nUse {SYNTAX}. It must match each example in full and must "
                'not match lines of other formats. Reply as {"pattern": "..."}.')
    else:
        user = (f"Write one regex and a replacement that hide a secret in this kind of line: {spec['about']}.\n"
                f"Examples, with the secret to hide:\n{ex}\n\nUse {SYNTAX}. Keep the key name and the rest of the line; "
                'replace only the secret, for example with "${1}<redacted>" when group 1 holds the key. It must not change '
                'ordinary lines that merely mention the key word. Reply as {"pattern": "...", "replacement": "..."}.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def extract(raw):
    """-> (pattern, replacement) or (None, None)."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None, None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None, None
    p = d.get("pattern") if isinstance(d, dict) else None
    r = d.get("replacement", "<redacted>") if isinstance(d, dict) else None
    if not isinstance(p, str) or not p or len(p) > 2000 or not isinstance(r, str) or len(r) > 200:
        return None, None
    return p, r
