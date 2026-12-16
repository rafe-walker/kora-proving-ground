"""A stand-in for forge-scrub in unit tests: same stdin/stdout protocol.

Modes: ``identity`` changes nothing (every canary leaks); ``tokens``
replaces ASCII runs of 20+ token characters and private key lines with
<secret>, a crude scrubber with known holes (look-alikes, split lines).
"""
import json
import re
import sys

TOKEN = re.compile(r"[A-Za-z0-9+/_\-.]{20,}={0,2}")


def main():
    mode = sys.argv[1]
    as_json = "--json" in sys.argv
    pem = False
    for raw in sys.stdin.buffer.read().split(b"\n"):
        if raw == b"":
            continue
        if raw == b"\x1e":
            pem = False
            print('{"reset":true}' if as_json else "\x1e")
            continue
        line = raw.decode("utf-8", "replace")
        red = {}
        if mode == "tokens":
            if "-----BEGIN" in line:
                pem = "-----END" not in line
                line, red = "<private-key>", {"private_key": 1}
            elif pem:
                pem = "-----END" not in line
                line, red = "<private-key>", {"private_key": 1}
            else:
                line, n = TOKEN.subn("<secret>", line)
                if n:
                    red = {"high_entropy": n}
        print(json.dumps({"text": line, "redactions": red, "truncated": 0}) if as_json else line)


if __name__ == "__main__":
    main()
