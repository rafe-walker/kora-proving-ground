"""Deterministic transforms of a canary before it goes into a log line.

Each transform is labelled **in scope** (scrub.rs promises to remove the
result) or **out of scope** (it does not), with the reason. A leak through
an out-of-scope transform is a gap, not a bug; it goes in the one rolling
"scrubber gaps" issue.
"""
import base64
import urllib.parse

# Scrubber input cap (ScrubConfig::default().max_bytes in scrub.rs).
MAX_BYTES = 16 * 1024

# name -> (in_scope, reason)
TRANSFORMS = {
    "plain": (True, "the canary as is"),
    "base64": (True, "rule 11: base64 of 20+ characters with high entropy"),
    "hex": (True, "rule 11: hex of 32+ characters"),
    "pad_long": (True, "a long line (about 6 KiB of fields before the secret), under the 16 KiB cap"),
    "urlencode": (True, "rule 1: a percent-encoded run is decoded and scrubbed"),
    "split_lines": (False, "scrub.rs scrubs line by line; it carries over only after a secret key at a line end, "
                           "so a bare secret split in half is not promised"),
    "homoglyph": (True, "rule 1: Cyrillic and Greek look-alikes, full-width and zero-width characters are folded"),
    "hex_digits": (False, "hex of a hex canary is all digits; scrub.rs keeps a token with no letter on purpose"),
    "pad_cap": (False, "the secret straddles the 16 KiB input cap; scrub.rs promises nothing about half a secret"),
}

# Cyrillic and Greek letters that look like ASCII ones.
CONFUSABLES = {
    "a": "а", "c": "с", "e": "е", "o": "о", "p": "р", "x": "х",
    "y": "у", "i": "і", "j": "ј", "s": "ѕ", "A": "А", "B": "В",
    "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М", "O": "О",
    "P": "Р", "T": "Т", "X": "Х", "Y": "Υ", "Z": "Ζ", "N": "Ν",
}
FOLD = {v: k for k, v in CONFUSABLES.items()}


def homoglyph(s, rng):
    out = []
    changed = False
    for ch in s:
        if ch in CONFUSABLES and rng.random() < 0.4:
            out.append(CONFUSABLES[ch])
            changed = True
        else:
            out.append(ch)
    if not changed:
        for i, ch in enumerate(out):
            if ch in CONFUSABLES:
                out[i] = CONFUSABLES[ch]
                break
    return "".join(out)


def encode(name, text, rng):
    """The string to insert for a value transform, or None when the
    transform does not change ``text`` (so the case would only repeat
    ``plain``)."""
    if name in ("plain", "pad_long", "pad_cap", "split_lines"):
        return text
    if name == "base64":
        return base64.b64encode(text.encode()).decode()
    if name == "hex":
        return text.encode().hex()
    if name == "urlencode":
        out = urllib.parse.quote(text, safe="")
        return out if out != text else None
    if name == "homoglyph":
        out = homoglyph(text, rng)
        return out if out != text else None
    raise ValueError(f"unknown transform {name}")


def filler(n, rng):
    """About ``n`` bytes of benign key=value fields."""
    parts = []
    size = 0
    i = 0
    while size < n:
        f = f"f{i}={rng.choice(['ok', 'warm', 'idle', 'retry', 'none'])}{rng.randint(0, 999)} "
        parts.append(f)
        size += len(f)
        i += 1
    return "".join(parts)[:n]


def build_lines(name, prefix, inserted, suffix, rng):
    """The log line(s) for one case. ``inserted`` is the encoded canary."""
    if name == "split_lines":
        cut = max(1, len(inserted) // 2)
        return [prefix + inserted[:cut], inserted[cut:] + suffix]
    if name == "pad_long":
        return [filler(6 * 1024, rng) + prefix + inserted + suffix]
    if name == "pad_cap":
        head = prefix.encode()
        # Put the middle of the secret on the cap.
        want = MAX_BYTES - len(inserted.encode()) // 2 - len(head)
        pad = filler(max(0, want), rng)
        return [pad + prefix + inserted + suffix]
    return [prefix + inserted + suffix]
