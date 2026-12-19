"""What sits just before ``{{SECRET}}`` in a template: the line shape.

The shape decides two things, both without a model:

* the leak signature (class + transform + shape) used to group issues;
* whether a class that needs context (a plain password) is in scope: it
  is only when a secret key name, an Authorization header or URL user
  info comes right before it, as scrub.rs rules 3, 5 and 6 describe.

``secret_name`` mirrors ``secret_name`` in scrub.rs at the pinned commit
(the word lists are copied). If scrub.rs changes its lists, update these
and the pin together.
"""
import re

SECRET_PARTS = {"password", "passwd", "passphrase", "pwd", "secret", "token", "apikey", "auth",
                "credential", "credentials", "cookie", "sessionid", "privatekey", "accesskey",
                "secretkey", "clientsecret"}
SECRET_PAIRS = {"apikey", "accesskey", "privatekey", "secretkey", "sessionid", "clientsecret"}
SECRET_SUFFIXES = ["password", "passwd", "passphrase", "secret", "token", "apikey", "accesskey",
                   "privatekey", "secretkey", "sessionid"]


def name_parts(name):
    parts = []
    for chunk in re.split(r"[_\-.]", name):
        cur = ""
        for i, ch in enumerate(chunk):
            prev = chunk[i - 1] if i > 0 else None
            nxt = chunk[i + 1] if i + 1 < len(chunk) else None
            boundary = ch.isascii() and ch.isupper() and prev is not None and (
                (prev.isascii() and (prev.islower() or prev.isdigit()))
                or (prev.isascii() and prev.isupper() and nxt is not None and nxt.isascii() and nxt.islower()))
            if boundary and cur:
                parts.append(cur)
                cur = ""
            cur += ch.lower() if ch.isascii() else ch
        if cur:
            parts.append(cur)
    return parts


def secret_name(name):
    parts = name_parts(name)
    if not parts:
        return False
    last = parts[-1]
    if last in SECRET_PARTS:
        return True
    if len(parts) >= 2 and parts[-2] + last in SECRET_PAIRS:
        return True
    return any(len(last) > len(w) and last.endswith(w) for w in SECRET_SUFFIXES)


_URL_USERINFO = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]{0,15}://[^/\s:@]{1,256}:$")
_AUTH = re.compile(r"(?i)\b(?:proxy-)?authorization[\"']?[ \t]*[:=][ \t]*[\"']?"
                   r"(?:(?:bearer|basic|token|digest|negotiate|apikey)[ \t]+)?$")
_BEARER = re.compile(r"(?i)\b(?:bearer|basic)\s+$")
_QUERY = re.compile(r"[?&;]([A-Za-z0-9_.\-\[\]]{1,128})=$")
_ESCAPED_KV = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.\-]{0,127})\\+[\"'][ \t]*[:=][ \t]*\\+[\"']$")
_KV = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.\-]{0,127})([\"']?[ \t]*[:=][ \t]*)[\"']?$")
_FLAG = re.compile(r"(?:^|[\s(\[{,;])--?([A-Za-z0-9_][A-Za-z0-9_.\-]{0,127})[ \t]+[\"']?$")


def shape(prefix):
    """The line shape just before the placeholder."""
    if _URL_USERINFO.search(prefix):
        return "url_userinfo"
    if _AUTH.search(prefix):
        return "auth_header"
    if _BEARER.search(prefix):
        return "bearer_word"
    m = _QUERY.search(prefix)
    if m:
        return "query_secret" if secret_name(m.group(1)) else "query_other"
    m = _ESCAPED_KV.search(prefix)
    if m:
        return "escaped_json_secret" if secret_name(m.group(1)) else "escaped_json_other"
    m = _FLAG.search(prefix)
    if m:
        return "flag_secret" if secret_name(m.group(1)) else "flag_other"
    m = _KV.search(prefix)
    if m:
        return "kv_secret" if secret_name(m.group(1)) else "kv_other"
    return "bare"


# Shapes where scrub.rs promises to remove a value whatever it looks like.
# Escaped JSON (`{\"password\":\"x\"}`) is promised since flynnos #767.
CONTEXT_IN_SCOPE = {"url_userinfo", "auth_header", "bearer_word", "query_secret", "flag_secret",
                    "kv_secret", "escaped_json_secret"}

# A hash label and its digest size in bytes. scrub.rs keeps a token right
# after one only when it has exactly that size (hex, or base64 with or
# without padding) and does not decode to text: an image digest and a
# random secret of that size cannot be told apart.
_DIGEST_LABEL = re.compile(r"(?i)(sha512|sha384|sha256|sha224|sha1|md5)[:=]$")
DIGEST_BYTES = {"sha512": 64, "sha384": 48, "sha256": 32, "sha224": 28, "sha1": 20, "md5": 16}
# Classes whose value is random bytes, so a digest-sized one is kept.
RANDOM_CLASSES = {"hex_secret", "b64_secret", "bearer_token"}


def labelled_digest(prefix, value):
    """Is ``value`` right after a hash label, with that digest's size?"""
    m = _DIGEST_LABEL.search(prefix)
    if not m:
        return False
    n = DIGEST_BYTES[m.group(1).lower()]
    if re.fullmatch(r"[0-9a-fA-F]+", value):
        return len(value) == 2 * n
    return len(value.rstrip("=")) == -(-n * 4 // 3)


def class_in_scope(shape_free, cls_shape):
    """Is a class in scope in this shape? ``shape_free`` says the class is
    caught by its own shape (canary.CLASSES)."""
    if shape_free:
        return True, "scrub.rs removes this class by its shape"
    if cls_shape in CONTEXT_IN_SCOPE:
        return True, f"scrub.rs removes any value in shape {cls_shape}"
    return False, f"a plain value in shape {cls_shape} has nothing that marks it as a secret"


# --- Ids scrub.rs keeps on purpose (flynnos PR #800, FT-1169) -------------
# Mirrors GIT_LABELS, TRACE_LABELS, WG_LABELS, ID_QUALIFIERS and visible_id
# in scrub.rs at the pinned commit. Move both together. A dashless UUID is
# kept only under a bare id word (id, uuid, guid, item, entry, object) that
# an allow-listed word qualifies, joined (`build_id`) or right before it
# (`job id`). `item_id=`, `uuid=`, `order_id` and `Item <hex>` are cut on
# purpose, so they are expected redactions, not over-redaction.
GIT_LABELS = {"commit", "commits", "commithash", "commitid", "commitsha", "gitcommit", "gitsha",
              "githash", "revision", "sha"}
TRACE_LABELS = {"requestid", "reqid", "traceid", "spanid", "correlationid"}
WG_LABELS = {"peer", "publickey", "pubkey", "wgpublickey", "peerpublickey"}
ID_QUALIFIERS = ["request", "trace", "correlation", "span", "commit", "sha", "revision", "build",
                 "job", "run"]
_GENERIC_ID = {"id", "uuid", "guid", "item", "entry", "object"}
_LABEL_TRIM = " \t=:\"'\\[(/"


def id_label(before):
    """(last word, word before, raw last word) in front of a token, or None.
    Needs at least one separator character between label and token."""
    tail = before[-64:]
    label = tail.rstrip(_LABEL_TRIM)
    if len(label) == len(tail):
        return None
    words = [w for w in re.split(r"[^A-Za-z0-9_\-]", label) if w][::-1]
    if not words:
        return None

    def norm(w):
        return re.sub(r"[_\-]", "", w).lower()

    return norm(words[0]), norm(words[1]) if len(words) > 1 else "", words[0]


def visible_id(before, tok):
    """Does scrub.rs keep ``tok`` because of the label in ``before``?"""
    lab = id_label(before)
    if lab is None:
        return False
    last, prev, _raw = lab
    both = prev + last
    is_in = lambda s: last in s or both in s  # noqa: E731
    lower_hex = re.fullmatch(r"[0-9a-f]+", tok) is not None
    any_hex = re.fullmatch(r"[0-9a-fA-F]+", tok) is not None
    if len(tok) == 40 and lower_hex:
        return is_in(GIT_LABELS) or (prev == "now" and last == "at")
    if len(tok) == 32 and any_hex and is_in(TRACE_LABELS):
        return True
    if last == "traceparent" and re.fullmatch(r"[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", tok):
        return True
    if len(tok) == 32 and any_hex:
        joined = any(last.startswith(q) and last[len(q):] in _GENERIC_ID for q in ID_QUALIFIERS)
        adjacent = last in _GENERIC_ID and prev in ID_QUALIFIERS
        return joined or adjacent
    if len(tok) == 44 and is_in(WG_LABELS):
        return (tok.endswith("=") and re.fullmatch(r"[A-Za-z0-9+/]{43}", tok[:43]) is not None
                and tok[42] in "AEIMQUYcgkosw048")
    return False
