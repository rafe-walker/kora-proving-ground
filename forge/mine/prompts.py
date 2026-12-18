"""Prompt and reading for job L."""
import json
import re

SYSTEM = "You read source code and list the log messages it can print. Reply with one JSON array and nothing else."


def messages(src, code):
    user = (f"This is part of {src['path']} from the open-source project {src['repo']}. Each line starts with its line number and a bar.\n\n"
            f"{code}\n\nList the log or console message strings that this code can print, at most 8. For each give the line "
            "number where the string is written and the string exactly as written in the code, including placeholders such as %s, "
            '%d or {0}. Reply as [{"line": 123, "format": "text exactly as in the code"}]. Use [] if there are none.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse(raw):
    m = re.search(r"\[.*\]", raw or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    out = []
    for d in data if isinstance(data, list) else []:
        if isinstance(d, dict) and isinstance(d.get("line"), int) and not isinstance(d["line"], bool) \
                and isinstance(d.get("format"), str):
            out.append({"line": d["line"], "format": d["format"][:300]})
    return out[:8]
