"""Download the pinned open-source files and check each one against its git blob id.

    python3 -m forge.mine.fetch --out src

Only https://raw.githubusercontent.com/<repo>/<commit>/<path> for the files in sources.json; at most 1 MiB
each; a file whose git blob hash does not match the pin is refused. Writes src/<name>.txt and src/sources.json.
"""
import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX = 1 << 20


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 (git's own object id, not security)


def load():
    return json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["sources"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    srcs = load()
    for s in srcs:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", s["repo"]) or not re.fullmatch(r"[0-9a-f]{40}", s["commit"]) \
                or not re.fullmatch(r"[0-9a-f]{40}", s["blob"]) or ".." in s["path"]:
            raise SystemExit(f"bad pin for {s['name']}")
        url = f"https://raw.githubusercontent.com/{s['repo']}/{s['commit']}/{s['path']}"
        with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 (fixed host, https)
            data = r.read(MAX + 1)
        if len(data) > MAX:
            raise SystemExit(f"{s['name']}: file over 1 MiB")
        if blob_id(data) != s["blob"]:
            raise SystemExit(f"{s['name']}: git blob id does not match the pin")
        (a.out / f"{s['name']}.txt").write_bytes(data)
        print(f"fetched {s['name']}: {len(data)} bytes, blob id ok")
    (a.out / "sources.json").write_text(json.dumps(srcs, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
