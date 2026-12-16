#!/usr/bin/env python3
"""Watch the media stack through its own APIs, the way a monitoring probe would.

  poller.py OUT.jsonl

Every 5 s it records a snapshot to OUT.jsonl: qBittorrent torrents and
connection status, Gluetun's Docker health, the arrs' health lists, Jellyfin's
active sessions, and the kill-switch counters (packets from the VPN container
that left by the runner's real interface or the fake internet, outside the
tunnel). When a part changes, one line goes to the journal (tag pg-apipoll),
so states that the apps never log, such as a stalled torrent, are visible.
"""

import json
import os
import subprocess
import sys
import syslog
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mapi  # noqa: E402

E = mapi.E


def safe(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - an unreachable API is itself a reading
        return {"error": str(exc)[:200]}


def qbit():
    q = mapi.QB()
    code, body = q.req("GET", "/transfer/info", timeout=4)
    if code != 200:
        return {"error": f"HTTP {code}"}
    info = json.loads(body)
    torrents = [
        {"name": t["name"], "state": t["state"], "progress": round(t["progress"], 3), "dlspeed": t["dlspeed"], "seeds": t["num_seeds"]}
        for t in q.info()
    ]
    return {"connection_status": info.get("connection_status"), "torrents": torrents}


def docker_health():
    out = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"], capture_output=True, text=True, timeout=10
    ).stdout
    res = {}
    for line in out.splitlines():
        name, state, status = (line.split("\t") + ["", ""])[:3]
        if name.startswith("pg-"):
            health = ""
            for h in ("(healthy)", "(unhealthy)", "(health: starting)"):
                if h in status:
                    health = h.strip("()")
            res[name] = state + (f"/{health}" if health else "")
    return res


def arr_health(app):
    a = mapi.Arr(app)
    return [f"{h.get('type')}: {h.get('source')}: {h.get('message')}" for h in a.req("GET", "/health", timeout=5)]


def jellyfin():
    j = mapi.JF()
    sessions = j.req("GET", "/Sessions?activeWithinSeconds=60", timeout=5)
    playing = [s.get("NowPlayingItem", {}).get("Name") for s in sessions if s.get("NowPlayingItem")]
    return {"playing": playing}


def counters():
    out = subprocess.run(["iptables", "-w", "-nvxL", "FORWARD"], capture_output=True, text=True, timeout=10).stdout
    out += subprocess.run(["iptables", "-w", "-nvxL", "DOCKER-USER"], capture_output=True, text=True, timeout=10).stdout
    res = {}
    for line in out.splitlines():
        for tag in ("pgm-leak-wan", "pgm-leak-inet", "pgm-tunnel"):
            if f"/* {tag} */" in line:
                parts = line.split()
                res[tag] = {"packets": int(parts[0]), "bytes": int(parts[1])}
    return res


def main():
    out = sys.argv[1]
    syslog.openlog("pg-apipoll", 0, syslog.LOG_DAEMON)
    last = {}
    while True:
        snap = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "containers": safe(docker_health),
            "qbittorrent": safe(qbit),
            "sonarr_health": safe(lambda: arr_health("sonarr")),
            "radarr_health": safe(lambda: arr_health("radarr")),
            "prowlarr_health": safe(lambda: arr_health("prowlarr")),
            "jellyfin": safe(jellyfin),
            "killswitch": safe(counters),
        }
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(snap) + "\n")
        for part, value in snap.items():
            if part == "ts":
                continue
            key = json.dumps(value, sort_keys=True)
            if part == "qbittorrent" and isinstance(value, dict) and "torrents" in value:
                # progress and speed change all the time; report only state changes
                key = json.dumps(
                    [value.get("connection_status")] + [(t["name"], t["state"]) for t in value["torrents"]], sort_keys=True
                )
            if part == "killswitch" and isinstance(value, dict) and "error" not in value:
                key = json.dumps({k: v["packets"] for k, v in value.items() if k != "pgm-tunnel"}, sort_keys=True)
            if last.get(part) != key:
                last[part] = key
                syslog.syslog(syslog.LOG_INFO, f"{part} {json.dumps(value, sort_keys=True)}"[:4000])
        time.sleep(5)


if __name__ == "__main__":
    main()
