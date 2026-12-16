"""Make untrusted text safe to keep or show.

* ``clean_model_line``: a line a model wrote, before it is used at all.
* ``normalize``: replace details that could be real (addresses, e-mail,
  host names, user names in home paths) with documentation values, before
  any of it goes into a public issue.
* ``issue_literal``: a JSON string literal with every character that could
  break out of a code fence, mention someone, or be read as markdown or
  HTML escaped, capped in length.
"""
import json
import re

MAX_LINE = 2000

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_NUMBERING = re.compile(r"^\s*(?:\d{1,3}[.)]|[-*\u2022])\s+")


def clean_model_line(s):
    """One model line, or None to drop it."""
    s = _CTRL.sub(" ", s).rstrip()
    s = _NUMBERING.sub("", s)
    if not s.strip() or s.lstrip().startswith("```"):
        return None
    if len(s) > MAX_LINE:
        s = s[:MAX_LINE]
    return s


_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{1,4}(?![\w:])")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63})*\.[A-Za-z]{2,24}\b")
_HOME = re.compile(r"(/home/|/Users/|/var/home/|[A-Za-z]:\\Users\\)([^/\\\s:\"']+)")
_HOST = re.compile(r"\b(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+"
                   r"(?:com|net|org|io|dev|app|co|us|uk|de|cloud|ai|me|info|biz|xyz|tv|local|lan|home|internal|corp)\b")
_KEEP_HOSTS = ("example.com", "example.org", "example.net", ".example", ".invalid", ".test", "localhost")


def normalize(s):
    s = _EMAIL.sub("user@example.com", s)
    s = _IPV4.sub(lambda m: m.group(0) if m.group(0).startswith(("127.", "0.0.0.0", "192.0.2.")) else "192.0.2.10", s)
    s = _IPV6.sub("2001:db8::10", s)
    s = _HOME.sub(lambda m: m.group(1) + "user", s)
    s = _HOST.sub(lambda m: m.group(0) if m.group(0).lower().endswith(_KEEP_HOSTS) else "host.example", s)
    return s


# Characters escaped in issue text, whatever their context.
_ESCAPE = {"`": "\\u0060", "@": "\\u0040", "<": "\\u003c", ">": "\\u003e", "&": "\\u0026",
           "'": "\\u0027", "|": "\\u007c", "#": "\\u0023", "[": "\\u005b", "]": "\\u005d",
           "*": "\\u002a", "_": "\\u005f", "~": "\\u007e", "!": "\\u0021"}


def issue_literal(s, cap=400):
    """A JSON string literal for ``s``, safe inside a code fence and in a
    shell single-quoted argument. ``json.loads`` gives back ``s`` (cut to
    ``cap`` characters)."""
    if s is None:
        return "null"
    s = s[:cap]
    lit = json.dumps(s, ensure_ascii=True)
    return "".join(_ESCAPE.get(ch, ch) for ch in lit)


_PLAIN = re.compile(r"[^A-Za-z0-9 _.,:;=+/()\-]")


def plain_word(s, cap=80):
    """A short label (class, transform, shape, software name) for the issue
    title or prose: letters, digits and a little punctuation only."""
    return _PLAIN.sub("", str(s))[:cap]
