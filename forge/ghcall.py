"""One place every Forge `gh` (and git) call goes through, so a single transient
GitHub error does not fail a whole job (FT-1265).

``call(args, ...)`` runs the command and returns the finished process. For ``gh``
it retries what is worth retrying, three times after the first try, waiting
5, 15 and 45 seconds:

* HTTP 502, 503 and 504, connection resets, timeouts (a hung call, or gh's own
  "timeout" / "timed out" text), and EOF on the connection;
* HTTP 429, waiting as long as the retry-after hint in the error says (capped),
  or the usual backoff when it gives none.

It never retries any other 4xx (404, 403, 422 ...) or any other failure: those
come back at once, as they did before. The caller decides what a non-zero
return code means (``check``). A command that is not ``gh`` is run once.
"""
import re
import subprocess
import time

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
    for attempt in range(len(BACKOFF) + 1):
        r = _run_once(args, input, cwd, env, timeout)
        if r.returncode == 0 or not is_gh or attempt == len(BACKOFF):
            return r
        wait = retry_wait(r.stderr, attempt)
        if wait is None:
            return r
        time.sleep(wait)
    return r  # not reached
