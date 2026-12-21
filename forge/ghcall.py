"""One place every Forge `gh` (and git) call goes through, so a single transient
GitHub error does not fail a whole job (FT-1265).

``call(args, ...)`` runs the command and returns the finished process. For ``gh``
it retries what is worth retrying, three times after the first try, waiting
5, 15 and 45 seconds:

* HTTP 502, 503 and 504, connection resets, timeouts (a hung call, or gh's own
  "timeout" / "timed out" text), and EOF on the connection;
* HTTP 429, waiting as long as the retry-after hint in the error says (capped),
  or the usual backoff when it gives none.

Writes are different: a 502 or a timeout can come back after GitHub already made
the issue, PR or comment, and a blind retry would make a second one. So:

* reads (list, view, search, api GET, clone ...) and edits that set state
  (``issue edit``, ``close``, ``reopen`` ...) retry as above;
* any other write retries on its own only when the failure was clearly before
  the request left this machine (connection refused, no such host, network
  unreachable, TLS handshake failure);
* ``issue create`` and ``pr create`` that fail in any other transient way first
  look for what they would have made (same exact title, or same head branch,
  created in the last 10 minutes). Found: that is the result. Not found: retry.
  If the look itself fails, the original error is raised and nothing is retried;
* ``issue comment`` looks for the same body among the issue's latest comments
  the same way;
* ``label create`` that says "already exists" counts as success.

It never retries any other 4xx (404, 403, 422 ...) or any other failure: those
come back at once, as they did before. The caller decides what a non-zero
return code means (``check``). A command that is not ``gh`` is run once.
"""
import json
import re
import subprocess
import time
from datetime import datetime, timezone

BACKOFF = (5, 15, 45)
RETRY_AFTER_CAP = 120
DEFAULT_TIMEOUT = 300

_STATUS = re.compile(r"\bHTTP[ /]?(?:\d\.\d )?(\d{3})\b", re.I)
_RETRY_AFTER = re.compile(r"retry[-_ ]after\W{0,3}(\d+)", re.I)
_TRANSIENT_TEXT = re.compile(
    r"bad gateway|service unavailable|gateway time-?out|connection reset|connection refused|"
    r"timed? ?out|timeout|unexpected eof|\beof\b|tls handshake|temporary failure|"
    r"server closed|broken pipe|network is unreachable|no such host",
    re.I,
)
_RETRYABLE_STATUS = {502, 503, 504}
_PRE_SEND = re.compile(
    r"connection refused|no such host|network is unreachable|tls handshake|"
    r"tls: |x509|could not resolve host|dial tcp: lookup",
    re.I,
)
RECHECK_WINDOW_S = 600
_STATE_EDITS = {"edit", "close", "reopen", "ready", "lock", "unlock"}
_READS = {"list", "view", "status", "search", "diff", "checks", "clone", "download", "watch", "get"}


def is_pre_send(stderr):
    return bool(_PRE_SEND.search(stderr or ""))


def _flag(args, name):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return None


def kind_of(args):
    """'read', 'edit' (idempotent write), 'create', 'comment', 'label' or 'write' (other)."""
    a = list(args[1:])
    if not a:
        return "read"
    if a[0] == "api":
        method = (_flag(a, "-X") or _flag(a, "--method") or "").upper()
        fields = any(x in ("-f", "-F", "--field", "--raw-field", "--input") for x in a)
        return "write" if (method not in ("", "GET") or fields) else "read"
    verb = a[1] if len(a) > 1 else ""
    if a[0] == "label" and verb == "create":
        return "label"
    if a[0] in ("issue", "pr") and verb == "create":
        return "create"
    if a[0] in ("issue", "pr") and verb == "comment":
        return "comment"
    if verb in _STATE_EDITS:
        return "edit"
    if verb in _READS:
        return "read"
    return "write"


def _now():
    return datetime.now(timezone.utc)


def _recent(created_at):
    try:
        t = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    return -60 <= (_now() - t).total_seconds() <= RECHECK_WINDOW_S


def _lookup(args, env, cwd):
    """Did a failed create or comment actually happen? Returns (found_stdout or None, looked_ok)."""
    a = list(args[1:])
    repo = _flag(a, "--repo") or _flag(a, "-R")
    if not repo:
        return None, False
    try:
        if len(a) > 1 and a[1] == "create":
            if a[0] == "issue":
                title = _flag(a, "--title")
                if not title:
                    return None, False
                # The newest issues, not a search: the search index can lag a fresh
                # issue by minutes, and a missed one here would be filed twice.
                r = call(["gh", "issue", "list", "--repo", repo, "--state", "all",
                          "--limit", "50", "--json", "number,title,url,createdAt"],
                         env=env, cwd=cwd)
                if r.returncode:
                    return None, False
                for x in json.loads(r.stdout or "[]"):
                    if x.get("title") == title and _recent(x.get("createdAt")):
                        return x["url"] + "\n", True
                return None, True
            head = _flag(a, "--head")
            if not head:
                return None, False
            r = call(["gh", "pr", "list", "--repo", repo, "--head", head.split(":")[-1], "--state", "all",
                      "--limit", "5", "--json", "url,createdAt"], env=env, cwd=cwd)
            if r.returncode:
                return None, False
            for x in json.loads(r.stdout or "[]"):
                if _recent(x.get("createdAt")):
                    return x["url"] + "\n", True
            return None, True
        # comment: positional number, body from --body or stdin
        number = a[2] if len(a) > 2 and not a[2].startswith("-") else None
        body = _flag(a, "--body")
        if body is None and _flag(a, "--body-file") == "-":
            body = _stdin_of.get(id(args))
        if not number or body is None:
            return None, False
        r = call(["gh", a[0], "view", number, "--repo", repo, "--json", "comments"], env=env, cwd=cwd)
        if r.returncode:
            return None, False
        for c in (json.loads(r.stdout or "{}").get("comments") or [])[-10:]:
            if (c.get("body") or "").strip() == body.strip() and _recent(c.get("createdAt")):
                return "", True
        return None, True
    except (ValueError, KeyError, IndexError, TypeError):
        return None, False


_stdin_of = {}


def retry_wait(stderr, attempt):
    """Seconds to wait before retry number ``attempt`` (0, 1, 2), or None if the
    failure is not worth retrying."""
    text = stderr or ""
    m = _STATUS.search(text)
    if m:
        code = int(m.group(1))
        if code == 429:
            h = _RETRY_AFTER.search(text)
            wait = int(h.group(1)) if h else BACKOFF[attempt]
            return min(max(wait, 1), RETRY_AFTER_CAP)
        if code in _RETRYABLE_STATUS:
            return BACKOFF[attempt]
        return None  # any other HTTP status, including every other 4xx
    if _TRANSIENT_TEXT.search(text):
        return BACKOFF[attempt]
    return None


def _run_once(args, input, cwd, env, timeout):
    """One try. A timeout comes back as a failed process (rc 124) with a plain
    'timed out' line, so the retry check sees it like any other transient error."""
    try:
        return subprocess.run(args, input=input, capture_output=True, text=True, errors="replace",
                              check=False, cwd=cwd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"{args[0]} timed out after {timeout}s")


def call(args, input=None, cwd=None, env=None, timeout=DEFAULT_TIMEOUT):
    """Run ``args``. Retry transient GitHub errors when ``args[0]`` is ``gh``."""
    is_gh = bool(args) and args[0] == "gh"
    kind = kind_of(args) if is_gh else None
    if input is not None:
        _stdin_of[id(args)] = input
    try:
        for attempt in range(len(BACKOFF) + 1):
            r = _run_once(args, input, cwd, env, timeout)
            if kind == "label" and r.returncode and "already exists" in (r.stderr or "").lower():
                return subprocess.CompletedProcess(args, 0, "", "")
            if r.returncode == 0 or not is_gh or attempt == len(BACKOFF):
                return r
            wait = retry_wait(r.stderr, attempt)
            if wait is None:
                return r
            if kind in ("create", "comment", "write") and not is_pre_send(r.stderr):
                if kind == "write":
                    return r  # might have been done; no safe way to look, so no blind retry
                # Wait first, so a create GitHub finished just after the error is visible.
                time.sleep(wait)
                found, looked = _lookup(args, env, cwd)
                if found is not None:
                    return subprocess.CompletedProcess(args, 0, found, "")
                if not looked:
                    return r  # could not tell whether it happened: report the failure
                continue
            time.sleep(wait)
        return r  # not reached
    finally:
        _stdin_of.pop(id(args), None)
