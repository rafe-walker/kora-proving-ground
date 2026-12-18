"""Cut a source file into windows that hold log calls, and number their lines."""
import re

LOGCALL = re.compile(r"(printk|pr_(err|warn|info|notice|debug)|dev_(err|warn|info|notice|dbg)|\blog_[a-z_]*\(|_LOGGER\.|"
                     r"\blogger\.|\.Log(Error|Warn|Info|Debug|Trace)\(|\bLogger\.)")
SIZE = 50  # lines per window; fits the 4k context of the pinned models with room for the reply


def windows(text, size=SIZE):
    """-> [{"start": 1-based first line, "end": last line, "hits": number of log calls}], only windows with hits."""
    lines = text.splitlines()
    out = []
    for s in range(0, len(lines), size):
        chunk = lines[s:s + size]
        hits = sum(1 for ln in chunk if LOGCALL.search(ln))
        if hits >= 2:
            out.append({"start": s + 1, "end": s + len(chunk), "hits": hits})
    return out


def pick(wins, n):
    """n windows spread evenly over the file, deterministic."""
    if n <= 0 or not wins:
        return []
    if n >= len(wins):
        return list(wins)
    step = len(wins) / n
    return [wins[int(i * step)] for i in range(n)]


def numbered(text, start, end):
    lines = text.splitlines()
    return "\n".join(f"{i}| {lines[i - 1][:160]}" for i in range(start, end + 1))
