#!/usr/bin/env python3
"""Add the media stack's logs to a bundle (runs on the runner, as root, after
the collector stopped).

  collect.py BUNDLE_DIR

- extra/containers/<name>.log: every line each container wrote (from the
  journald log driver, so removed and recreated containers are kept),
  "ISO time  stream  line", from the stack's start.
- docker-events.jsonl: the container log lines from the collection window are
  merged in as {"Type":"container","Action":"log",...} records, then the file
  is sorted by time.
- extra/app-logs/<app>/: the apps' own log files (Jellyfin's FFmpeg logs,
  the arrs' log files, qBittorrent's log, Bazarr's log).
- extra/api-poll.jsonl, extra/containers/ps.txt, extra/killswitch.txt.
- Finally every per-run key, token and WireGuard key is replaced by
  <redacted-run-secret> in every bundle file.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VAR = "/var/tmp/pg-media"
CFG = VAR + "/config"
STATE = VAR + "/state"


def journal_lines():
    # Every value the CONTAINER_NAME field took, then each container's entries.
    cmd = ["journalctl", "--no-pager", "-F", "CONTAINER_NAME"]
    names = subprocess.run(cmd, capture_output=True, text=True).stdout.split()
    out = {}
    for name in names:
        res = subprocess.run(
            ["journalctl", "-o", "json", "--no-pager", f"CONTAINER_NAME={name}"], capture_output=True, text=True
        )
        rows = []
        for line in res.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            msg = e.get("MESSAGE", "")
            if isinstance(msg, list):
                msg = bytes(msg).decode("utf-8", "replace")
            rows.append(
                {
                    "us": int(e.get("__REALTIME_TIMESTAMP", "0")),
                    "id": e.get("CONTAINER_ID_FULL") or e.get("CONTAINER_ID", ""),
                    "stream": "stderr" if e.get("PRIORITY") == "3" else "stdout",
                    "msg": msg,
                }
            )
        out[name] = rows
    return out


def iso(us):
    import datetime

    return datetime.datetime.fromtimestamp(us / 1e6, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def window_start(bundle):
    try:
        with open(os.path.join(bundle, "journal.jsonl"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    return int(json.loads(line)["__REALTIME_TIMESTAMP"])
                except (ValueError, KeyError):
                    continue
    except OSError:
        pass
    return 0


def copy_app_logs(bundle):
    dest = os.path.join(bundle, "extra", "app-logs")
    pats = {
        "jellyfin": [CFG + "/jellyfin/config/log/*"],
        "sonarr": [CFG + "/sonarr/logs/*.txt"],
        "radarr": [CFG + "/radarr/logs/*.txt"],
        "prowlarr": [CFG + "/prowlarr/logs/*.txt"],
        "bazarr": [CFG + "/bazarr/log/*.log*"],
        "qbittorrent": [CFG + "/qbittorrent/qBittorrent/logs/*.log", CFG + "/qbittorrent/qBittorrent/data/logs/*.log"],
        "seeder": [CFG + "/seeder/qBittorrent/logs/*.log", CFG + "/seeder/qBittorrent/data/logs/*.log"],
    }
    for app, globs in pats.items():
        for pat in globs:
            for f in glob.glob(pat):
                if os.path.isfile(f) and os.path.getsize(f) < 50 * 1024 * 1024:
                    os.makedirs(os.path.join(dest, app), exist_ok=True)
                    shutil.copy2(f, os.path.join(dest, app, os.path.basename(f)))


def secrets_to_scrub():
    vals = set()
    for path in (STATE + "/keys.env", STATE + "/gluetun.env"):
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    if "=" in line:
                        k, v = line.rstrip("\n").split("=", 1)
                        if re.search(r"KEY|PASS|TOKEN", k) and len(v) >= 8:
                            vals.add(v)
        except OSError:
            pass
    for f in glob.glob(CFG + "/wg/**/*", recursive=True):
        if os.path.isfile(f) and os.path.getsize(f) < 4096:
            try:
                text = open(f, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            for m in re.findall(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=", text):
                vals.add(m)
    return sorted(vals, key=len, reverse=True)


def scrub(bundle, vals):
    if not vals:
        return 0
    n = 0
    enc = [(v.encode(), b"<redacted-run-secret>") for v in vals]
    for root, _, files in os.walk(bundle):
        for name in files:
            path = os.path.join(root, name)
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            new = data
            for a, b in enc:
                if a in new:
                    new = new.replace(a, b)
            if new != data:
                n += 1
                with open(path, "wb") as fh:
                    fh.write(new)
    return n


def main():
    bundle = sys.argv[1]
    extra = os.path.join(bundle, "extra")
    cdir = os.path.join(extra, "containers")
    os.makedirs(cdir, exist_ok=True)
    start = window_start(bundle)
    logs = journal_lines()
    records = []
    for name, rows in logs.items():
        with open(os.path.join(cdir, f"{name}.log"), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(f"{iso(r['us'])}  {r['stream']}  {r['msg']}\n")
                if r["us"] >= start:
                    records.append(
                        {
                            "status": "log",
                            "id": r["id"],
                            "from": "",
                            "Type": "container",
                            "Action": "log",
                            "Actor": {"ID": r["id"], "Attributes": {"name": name, "stream": r["stream"], "line": r["msg"]}},
                            "scope": "local",
                            "time": r["us"] // 1000000,
                            "timeNano": r["us"] * 1000,
                        }
                    )
    events_path = os.path.join(bundle, "docker-events.jsonl")
    events = []
    try:
        with open(events_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    events += records
    events.sort(key=lambda e: int(e.get("timeNano") or 0))
    with open(events_path, "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    copy_app_logs(bundle)
    if os.path.exists(STATE + "/api-poll.jsonl"):
        shutil.copy2(STATE + "/api-poll.jsonl", os.path.join(extra, "api-poll.jsonl"))
    for src in glob.glob(STATE + "/*.txt"):
        shutil.copy2(src, os.path.join(extra, os.path.basename(src)))
    with open(os.path.join(cdir, "ps.txt"), "w", encoding="utf-8") as fh:
        fh.write(
            subprocess.run(
                ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}"], capture_output=True, text=True
            ).stdout
        )
    with open(os.path.join(extra, "killswitch.txt"), "w", encoding="utf-8") as fh:
        for chain in ("DOCKER-USER", "FORWARD"):
            fh.write(subprocess.run(["iptables", "-w", "-nvxL", chain], capture_output=True, text=True).stdout)
    n = scrub(bundle, secrets_to_scrub())
    print(f"collect: {len(logs)} containers, {len(records)} log records merged, {n} files scrubbed", file=sys.stderr)


if __name__ == "__main__":
    main()
