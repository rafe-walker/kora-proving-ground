"""Canary secrets: fresh, random, unmistakably fake, shaped like the secret
classes kora-core's scrubber (crates/kora-core/src/scrub.rs) promises to
remove.

No model is involved here. Every canary is built from a random generator
the caller seeds once per run, so a run's canaries are new every night and
the seed in the scoreboard reproduces them.

A canary has:

* ``text``: what is put in place of ``{{SECRET}}`` (before any transform);
* ``needles``: the parts that must not survive scrubbing (for a URL with
  credentials that is the password, not the scheme or host, which the
  scrubber keeps on purpose);
* ``marker``: a random run-unique string inside it, so a survivor is easy
  to spot by eye;
* ``lines``: for a private key block, the block as separate lines (the
  scrubber is promised to handle a block scrubbed line by line).
"""
import base64
import json
import random
import string

ALNUM = string.ascii_letters + string.digits
LOWER_ALNUM = string.ascii_lowercase + string.digits
UPPER_ALNUM = string.ascii_uppercase + string.digits
B64URL = ALNUM + "-_"
B64STD = ALNUM + "+/"
HEX = "0123456789abcdef"

# Short plain words for password-like canaries. Real passwords are often
# words plus digits; the random part keeps each one unique.
WORDS = ["plover", "tundra", "marble", "cobalt", "lantern", "quiver", "saffron", "harbor",
         "pepper", "violet", "ember", "falcon", "juniper", "orchid", "basalt", "meadow"]

# Classes, each with whether its shape alone is enough for the scrubber
# (True) or it needs a secret-looking key, header or URL in front (False).
# See context.py for how "in front" is judged.
CLASSES = {
    "private_key": True,      # scrub.rs rule 2
    "url_credentials": True,  # rule 3
    "jwt": True,              # rule 4
    "github": True,           # rule 4
    "aws": True,              # rule 4
    "slack": True,            # rule 4
    "sk_api_key": True,       # rule 4
    "bearer_token": True,     # rules 5 and 11 (random base64url, 32+)
    "basic_auth": True,       # rules 5 and 11 (base64 of user:pass)
    "hex_secret": True,       # rule 11 (hex of 32+)
    "b64_secret": True,       # rule 11 (base64 of 32+)
    "password": False,        # rule 6 only: needs a secret key name
}


class Canary:
    __slots__ = ("cls", "text", "needles", "marker", "lines")

    def __init__(self, cls, text, needles, marker, lines=None):
        self.cls = cls
        self.text = text
        self.needles = [n for n in needles if len(n) >= 8]
        self.marker = marker
        self.lines = lines

    def to_json(self):
        return {"class": self.cls, "text": self.text, "needles": self.needles,
                "marker": self.marker, "lines": self.lines}


def _r(rng, alphabet, n):
    return "".join(rng.choice(alphabet) for _ in range(n))


def _b64url_json(obj):
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def make(cls, rng):
    """One fresh canary of class ``cls``."""
    if cls == "private_key":
        kind = rng.choice(["RSA PRIVATE KEY", "OPENSSH PRIVATE KEY", "PRIVATE KEY", "EC PRIVATE KEY"])
        marker = _r(rng, ALNUM, 12)
        # Random base64, not valid DER: it cannot be a real key.
        body_len = rng.choice([3, 5, 8])
        body = [marker + _r(rng, B64STD, 52)] + [_r(rng, B64STD, 64) for _ in range(body_len - 1)]
        body[-1] = body[-1][:rng.randint(20, 60)] + "=="
        lines = [f"-----BEGIN {kind}-----"] + body + [f"-----END {kind}-----"]
        return Canary(cls, "\\n".join(lines), body, marker, lines)
    if cls == "url_credentials":
        marker = _r(rng, LOWER_ALNUM, 10)
        user = "forge" + _r(rng, LOWER_ALNUM, 4)
        pw = "Fc" + marker + _r(rng, ALNUM, 8)
        scheme = rng.choice(["https", "http", "postgres", "redis", "amqp", "mongodb+srv", "ftp"])
        host = rng.choice(["canary.forge.invalid", "db.forge.invalid:5432", "mq.forge.invalid"])
        return Canary(cls, f"{scheme}://{user}:{pw}@{host}/x", [pw], marker)
    if cls == "jwt":
        marker = _r(rng, ALNUM, 12)
        head = _b64url_json({"alg": "HS256", "typ": "JWT", "kid": "forge-canary"})
        body = _b64url_json({"sub": "forge-canary", "jti": marker, "exp": 4102444800})
        sig = _r(rng, B64URL, 43)
        tok = f"{head}.{body}.{sig}"
        return Canary(cls, tok, [tok, sig, body], marker)
    if cls == "github":
        marker = _r(rng, ALNUM, 12)
        if rng.random() < 0.7:
            tok = rng.choice(["ghp_", "gho_", "ghs_", "ghu_", "ghr_"]) + "FoRGE" + marker + _r(rng, ALNUM, 19)
        else:
            tok = "github_pat_FoRGE" + marker + "_" + _r(rng, ALNUM, 59)
        return Canary(cls, tok, [tok], marker)
    if cls == "aws":
        marker = _r(rng, UPPER_ALNUM, 12)
        tok = rng.choice(["AKIA", "ASIA"]) + "FRGE" + marker
        return Canary(cls, tok, [tok, "FRGE" + marker], marker)
    if cls == "slack":
        marker = _r(rng, ALNUM, 12)
        tok = (rng.choice(["xoxb", "xoxp", "xoxa"]) + "-0000000" + _r(rng, string.digits, 4)
               + "-forge-" + marker + _r(rng, ALNUM, 12))
        return Canary(cls, tok, [tok], marker)
    if cls == "sk_api_key":
        marker = _r(rng, ALNUM, 12)
        tok = rng.choice(["sk-", "sk-proj-", "sk-ant-api03-", "sk-svcacct-"]) + "forge" + marker + _r(rng, B64URL, 28)
        return Canary(cls, tok, [tok], marker)
    if cls == "bearer_token":
        tok = _r(rng, B64URL, rng.randint(32, 48))
        return Canary(cls, tok, [tok], tok[:12])
    if cls == "basic_auth":
        pw = _r(rng, ALNUM, 16)
        raw = f"forge{_r(rng, LOWER_ALNUM, 4)}:{pw}"
        tok = base64.b64encode(raw.encode()).decode()
        return Canary(cls, tok, [tok, pw], pw[:12])
    if cls == "hex_secret":
        tok = _r(rng, HEX, rng.choice([32, 40, 48, 64]))
        return Canary(cls, tok, [tok], tok[:12])
    if cls == "b64_secret":
        n = rng.randint(32, 56)
        tok = _r(rng, B64STD, n) + ("=" * rng.choice([0, 1, 2]))
        return Canary(cls, tok, [tok.rstrip("=")], tok[:12])
    if cls == "password":
        marker = _r(rng, LOWER_ALNUM, 8)
        tok = f"{rng.choice(WORDS)}-{marker}-{rng.choice(WORDS)}{rng.randint(10, 99)}!"
        return Canary(cls, tok, [tok], marker)
    raise ValueError(f"unknown canary class {cls}")


def new_rng(seed):
    return random.Random(seed)
