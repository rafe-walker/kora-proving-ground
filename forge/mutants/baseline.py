"""Did cargo-mutants' unmutated baseline run out of time (as opposed to failing to build or pass)?

    python3 -m forge.mutants.baseline shard-out/run.log      # exit 0: it timed out, 1: it did not

cargo-mutants exits 4 when the unmutated tree "did not build or its tests failed", and that one code
also covers the baseline hitting `--timeout`. A cold, slow runner took 60 s for flynnos' own passing
tests (FT-1299), and the Forge filed "flynnos did not build". A timeout says nothing about flynnos:
the shard is run again with a longer limit, and if that also times out the shard fails as a Forge
problem, never as build_failed.
"""
import re
import sys
from pathlib import Path

_RESULT = re.compile(r"^\W*result: (\w+)\s*$", re.M)
# lines cargo-mutants prints once it is past the baseline and testing mutants
_PAST_BASELINE = re.compile(r"^\W*(?:caught|missed|unviable|timeout)\b", re.M | re.I)


def baseline_timed_out(text):
    """True when the baseline's own result (the first `result:` line) is Timeout."""
    past = _PAST_BASELINE.search(text or "")
    head = (text or "")[: past.start()] if past else (text or "")
    m = _RESULT.findall(head)
    return bool(m) and m[-1] == "Timeout"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    try:
        text = Path(argv[0]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 1
    return 0 if baseline_timed_out(text) else 1


if __name__ == "__main__":
    sys.exit(main())
