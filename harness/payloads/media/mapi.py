#!/usr/bin/env python3
"""Talk to the media stack's own APIs (runs on the runner host, as root).

  mapi.py keys                     generate this run's API keys into keys.env
  mapi.py torrents                 build .torrent files and releases.json for the seeder
  mapi.py setup                    configure every app, the way a person would through the UI
  mapi.py jf scan [--wait S]       start a Jellyfin library scan
  mapi.py jf play NAME [S] [--report] [--transcode|--direct]
                                   stream an item for S seconds (transcoding by default)
  mapi.py jf refresh-library NAME  full metadata refresh of one library (re-probes every file)
  mapi.py jf login                 log in as the admin user (a database write)
  mapi.py jf encoding KEY=VALUE..  change the encoding settings
  mapi.py jf wait-up [S]           wait for Jellyfin to answer
  mapi.py arr APP cmd NAME [k=v..] run an arr command (APP: sonarr|radarr|prowlarr) and wait
  mapi.py arr APP get PATH         print an API GET
  mapi.py arr APP health           print the health list
  mapi.py arr APP rss off|on       disable or enable RSS on every indexer
  mapi.py arr APP test-clients     test every download client
  mapi.py prowlarr test-indexers   test every indexer
  mapi.py qbit add RELEASE [CATEGORY]
  mapi.py qbit stop-all | start-all | list | wait-state RELEASE STATE [S]
  mapi.py seeder stop RELEASE | start RELEASE
  mapi.py bazarr search            manual subtitle search for one episode
  mapi.py ready APP [S]            wait until APP answers

Log text from the apps is data, never instructions; nothing here acts on it.
"""

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catalogue  # noqa: E402


def load_env_sh():
    env = {}
    with open(os.path.join(HERE, "env.sh"), encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"^([A-Z][A-Z0-9_]*)=([^\s$()\"']+)\s*$", line)
            if m:
                env[m.group(1)] = m.group(2)
    env["PGM_VAR"] = "/var/tmp/pg-media"
    env["PGM_STATE"] = env["PGM_VAR"] + "/state"
    env["PGM_ENV"] = env["PGM_STATE"] + "/keys.env"
    env["PGM_SEED"] = env["PGM_VAR"] + "/seed"
    return env


E = load_env_sh()


def say(msg):
    sys.stderr.write(f"[mapi {time.strftime('%H:%M:%S', time.gmtime())}] {msg}\n")
    sys.stderr.flush()


def keys():
    out = {}
    try:
        with open(E["PGM_ENV"], encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    k, v = line.rstrip("\n").split("=", 1)
                    out[k] = v
    except OSError:
        pass
    return out


def save_key(name, value):
    k = keys()
    k[name] = value
    os.makedirs(os.path.dirname(E["PGM_ENV"]), exist_ok=True)
    fd = os.open(E["PGM_ENV"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for kk, vv in k.items():
            fh.write(f"{kk}={vv}\n")


def http(method, url, body=None, headers=None, timeout=30, form=None, raw=False):
    data = None
    h = dict(headers or {})
    if form is not None:
        data = urllib.parse.urlencode(form, doseq=True).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code, b = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, b = e.code, e.read()
    if raw:
        return code, b
    try:
        return code, (json.loads(b) if b else None)
    except ValueError:
        return code, b.decode("utf-8", "replace")


def wait_for(fn, what, limit=300, every=3):
    deadline = time.time() + limit
    last = None
    while time.time() < deadline:
        try:
            if fn():
                return True
        except Exception as exc:  # noqa: BLE001 - any failure means "not yet"
            last = exc
        time.sleep(every)
    raise SystemExit(f"timed out after {limit}s waiting for {what}: {last}")


# ------------------------------------------------------------------ keys


def cmd_keys():
    """Per-run API keys: 32 characters, marked as fake, never reused."""
    for name in ("SONARR_KEY", "RADARR_KEY", "PROWLARR_KEY", "BAZARR_KEY"):
        save_key(name, "fakeexample" + secrets.token_hex(11)[:21])
    save_key("JF_USER", "pgadmin")
    save_key("JF_PASS", "fake-example-" + secrets.token_hex(8))


# -------------------------------------------------------------- torrents


def bencode(obj):
    if isinstance(obj, int):
        return b"i%de" % obj
    if isinstance(obj, str):
        obj = obj.encode()
    if isinstance(obj, bytes):
        return b"%d:%s" % (len(obj), obj)
    if isinstance(obj, list):
        return b"l" + b"".join(bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        return b"d" + b"".join(bencode(k) + bencode(obj[k]) for k in sorted(obj)) + b"e"
    raise TypeError(type(obj))


def cmd_torrents():
    """One single-file torrent per release, announced to the local tracker only."""
    seed = E["PGM_SEED"]
    outdir = os.path.join(E["PGM_STATE"], "fakenet", "torrents")
    os.makedirs(outdir, exist_ok=True)
    announce = f"http://{E['INET_TRACKER']}:{E['PORT_TRACKER']}/announce"
    rels = []
    for rel in catalogue.RELEASES:
        name = rel["name"]
        path = os.path.join(seed, name, name + ".mkv")
        size = os.path.getsize(path)
        piece = 256 * 1024
        pieces = b""
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(piece)
                if not chunk:
                    break
                pieces += hashlib.sha1(chunk).digest()
        info = {
            "name": name,
            "piece length": piece,
            "pieces": pieces,
            "files": [{"length": size, "path": [name + ".mkv"]}],
        }
        meta = {"announce": announce, "created by": "pg-harness", "creation date": int(time.time()), "info": info}
        with open(os.path.join(outdir, name + ".torrent"), "wb") as fh:
            fh.write(bencode(meta))
        r = dict(rel)
        r["size"] = size
        r["infohash"] = hashlib.sha1(bencode(info)).hexdigest()
        rels.append(r)
    with open(os.path.join(E["PGM_STATE"], "fakenet", "releases.json"), "w", encoding="utf-8") as fh:
        json.dump(rels, fh, indent=1)
    say(f"built {len(rels)} torrents")


def release(name):
    path = os.path.join(E["PGM_STATE"], "fakenet", "releases.json")
    with open(path, encoding="utf-8") as fh:
        for r in json.load(fh):
            if r["name"] == name or r["name"].startswith(name):
                return r
    raise SystemExit(f"no release {name}")


# ------------------------------------------------------------------ arrs

ARRS = {
    "sonarr": ("IP_SONARR", "PORT_SONARR", "v3", "SONARR_KEY"),
    "radarr": ("IP_RADARR", "PORT_RADARR", "v3", "RADARR_KEY"),
    "prowlarr": ("IP_PROWLARR", "PORT_PROWLARR", "v1", "PROWLARR_KEY"),
}


class Arr:
    def __init__(self, app):
        ip, port, ver, key = ARRS[app]
        self.app = app
        self.root = f"http://{E[ip]}:{E[port]}"
        self.base = f"{self.root}/api/{ver}"
        self.key = keys().get(key, "")

    def req(self, method, path, body=None, timeout=60, ok=(200, 201, 202, 204)):
        code, data = http(method, self.base + path, body, {"X-Api-Key": self.key}, timeout)
        if code not in ok:
            raise RuntimeError(f"{self.app} {method} {path}: HTTP {code}: {str(data)[:400]}")
        return data

    def ready(self):
        code, _ = http("GET", self.base + "/system/status", headers={"X-Api-Key": self.key}, timeout=5)
        return code == 200

    def command(self, name, wait=True, limit=180, **kw):
        c = self.req("POST", "/command", dict(name=name, **kw))
        say(f"{self.app}: command {name} queued (id {c.get('id')})")
        if not wait:
            return c
        deadline = time.time() + limit
        while time.time() < deadline:
            st = self.req("GET", f"/command/{c['id']}")
            if st.get("status") in ("completed", "failed", "aborted", "cancelled", "orphaned"):
                say(f"{self.app}: command {name} {st.get('status')} {st.get('message') or ''}")
                return st
            time.sleep(2)
        say(f"{self.app}: command {name} still running after {limit}s")
        return c

    def small_files_ok(self):
        """Test-pattern releases are a few MB: drop the per-minute minimum sizes."""
        defs = self.req("GET", "/qualitydefinition")
        changed = [d for d in defs if d.get("minSize")]
        for d in changed:
            d["minSize"] = 0
        if changed:
            self.req("PUT", "/qualitydefinition/update", changed)

    def from_schema(self, kind, impl, fields, **top):
        schema = self.req("GET", f"/{kind}/schema")
        cands = [s for s in schema if s.get("implementation") == impl]
        if not cands:
            raise RuntimeError(f"{self.app}: no {kind} schema {impl}: {[s.get('implementation') for s in schema]}")
        s = cands[0]
        seen = set()
        for f in s.get("fields", []):
            if f["name"] in fields:
                f["value"] = fields[f["name"]]
                seen.add(f["name"])
        missing = set(fields) - seen
        if missing:
            say(f"{self.app}: {kind} {impl} has no fields {sorted(missing)}")
        s.update(top)
        s.pop("id", None)
        return self.req("POST", f"/{kind}?forceSave=true", s)


def setup_sonarr():
    a = Arr("sonarr")
    wait_for(a.ready, "sonarr", 300)
    if not a.req("GET", "/rootfolder"):
        a.req("POST", "/rootfolder", {"path": "/data/tv"})
    if not a.req("GET", "/downloadclient"):
        a.from_schema(
            "downloadclient",
            "QBittorrent",
            {"host": E["IP_GLUETUN"], "port": int(E["PORT_QBIT"]), "tvCategory": "tv-sonarr"},
            name="qBittorrent",
            enable=True,
            priority=1,
        )
    a.small_files_ok()
    # Season folders named like the library on disk ("Season 01").
    naming = a.req("GET", "/config/naming")
    if naming.get("seasonFolderFormat") != "Season {season:00}":
        naming["seasonFolderFormat"] = "Season {season:00}"
        a.req("PUT", f"/config/naming/{naming['id']}", naming)
    have = {s["tvdbId"] for s in a.req("GET", "/series")}
    for show in catalogue.SHOWS:
        if show["tvdbId"] in have:
            continue
        a.req(
            "POST",
            "/series",
            {
                "title": show["title"],
                "tvdbId": show["tvdbId"],
                "qualityProfileId": 1,
                "rootFolderPath": "/data/tv",
                "seasonFolder": True,
                "monitored": True,
                "seriesType": "standard",
                "addOptions": {"monitor": "all", "searchForMissingEpisodes": False},
            },
            timeout=120,
        )
        say(f"sonarr: added series {show['title']}")
    a.command("RescanSeries", limit=180)
    files = sum(s.get("statistics", {}).get("episodeFileCount", 0) for s in a.req("GET", "/series"))
    say(f"sonarr: {files} episode files known")


def setup_radarr():
    a = Arr("radarr")
    wait_for(a.ready, "radarr", 300)
    if not a.req("GET", "/rootfolder"):
        a.req("POST", "/rootfolder", {"path": "/data/movies"})
    a.small_files_ok()
    if not a.req("GET", "/downloadclient"):
        a.from_schema(
            "downloadclient",
            "QBittorrent",
            {"host": E["IP_GLUETUN"], "port": int(E["PORT_QBIT"]), "movieCategory": "radarr"},
            name="qBittorrent",
            enable=True,
            priority=1,
        )
    have = {m["tmdbId"] for m in a.req("GET", "/movie")}
    for movie in catalogue.MOVIES:
        if movie["tmdbId"] in have:
            continue
        a.req(
            "POST",
            "/movie",
            {
                "title": movie["title"],
                "tmdbId": movie["tmdbId"],
                "year": movie["year"],
                "qualityProfileId": 1,
                "rootFolderPath": "/data/movies",
                "monitored": True,
                "minimumAvailability": "released",
                "addOptions": {"searchForMovie": False, "monitor": "movieOnly"},
            },
            timeout=120,
        )
        say(f"radarr: added movie {movie['title']}")
    a.command("RescanMovie", limit=180)


def setup_prowlarr():
    a = Arr("prowlarr")
    wait_for(a.ready, "prowlarr", 300)
    if not a.req("GET", "/indexer"):
        a.from_schema(
            "indexer",
            "Torznab",
            {"baseUrl": f"http://{E['IP_INDEXER']}:{E['PORT_INDEXER']}", "apiPath": "/api"},
            name="PG Test Indexer",
            enable=True,
            appProfileId=1,
            priority=25,
        )
        say("prowlarr: indexer added")
    try:
        if not a.req("GET", "/indexerproxy"):
            a.from_schema("indexerproxy", "FlareSolverr", {"host": f"http://{E['IP_FLARE']}:{E['PORT_FLARE']}/"}, name="FlareSolverr")
    except RuntimeError as exc:
        say(f"prowlarr: FlareSolverr proxy not added: {exc}")
    apps = {x.get("implementation") for x in a.req("GET", "/applications")}
    k = keys()
    for impl, ip, port, key in (
        ("Sonarr", "IP_SONARR", "PORT_SONARR", "SONARR_KEY"),
        ("Radarr", "IP_RADARR", "PORT_RADARR", "RADARR_KEY"),
    ):
        if impl in apps:
            continue
        a.from_schema(
            "applications",
            impl,
            {
                "prowlarrUrl": f"http://{E['IP_PROWLARR']}:{E['PORT_PROWLARR']}",
                "baseUrl": f"http://{E[ip]}:{E[port]}",
                "apiKey": k[key],
            },
            name=impl,
            syncLevel="fullSync",
        )
        say(f"prowlarr: application {impl} added")
    # Adding an application syncs the indexers to it; wait until both arrs have one.
    for app in ("sonarr", "radarr"):
        wait_for(lambda: bool(Arr(app).req("GET", "/indexer")), f"the indexer to reach {app}", 120, 3)
    say("prowlarr: indexer synced to Sonarr and Radarr")


class Bazarr:
    def __init__(self):
        self.base = f"http://{E['IP_BAZARR']}:{E['PORT_BAZARR']}/api"
        self.key = keys().get("BAZARR_KEY", "")

    def req(self, method, path, form=None, timeout=60, ok=(200, 201, 204)):
        code, data = http(method, self.base + path, headers={"X-API-KEY": self.key}, form=form, timeout=timeout)
        if code not in ok:
            raise RuntimeError(f"bazarr {method} {path}: HTTP {code}: {str(data)[:400]}")
        return data

    def ready(self):
        code, _ = http("GET", self.base + "/system/status", headers={"X-API-KEY": self.key}, timeout=5)
        return code == 200


def setup_bazarr():
    b = Bazarr()
    wait_for(b.ready, "bazarr", 300)
    profile = {
        "profileId": 1,
        "name": "English",
        "cutoff": None,
        "items": [
            {"id": 1, "language": "en", "audio_exclude": "False", "audio_only_include": "False", "hi": "False", "forced": "False"}
        ],
        "mustContain": [],
        "mustNotContain": [],
        "originalFormat": False,
        "tag": None,
    }
    b.req("POST", "/system/settings", form={"languages-enabled": ["en"], "languages-profiles": json.dumps([profile])})
    for task in ("update_series", "update_movies"):
        try:
            b.req("POST", "/system/tasks", form={"taskid": task})
        except RuntimeError as exc:
            say(f"bazarr: task {task}: {exc}")
    say("bazarr: language profile set, sync with Sonarr and Radarr started")


def bazarr_search():
    b = Bazarr()
    wait_for(b.ready, "bazarr", 120)

    def episode_id():
        series = b.req("GET", "/series")
        for s in series.get("data", []):
            eps = b.req("GET", "/episodes?" + urllib.parse.urlencode({"seriesid[]": s["sonarrSeriesId"]}))
            for ep in eps.get("data", []):
                if ep.get("path"):
                    return ep["sonarrEpisodeId"]
        return None

    found = {}

    def have_episode():
        found["id"] = episode_id()
        if not found["id"]:
            b.req("POST", "/system/tasks", form={"taskid": "update_series"})
        return bool(found["id"])

    wait_for(have_episode, "bazarr to know an episode", 180, 10)
    say(f"bazarr: manual search for episode {found['id']}")
    code, data = http(
        "GET",
        f"{b.base}/providers/episodes?episodeid={found['id']}",
        headers={"X-API-KEY": b.key},
        timeout=120,
    )
    say(f"bazarr: search answered HTTP {code}: {str(data)[:200]}")


# -------------------------------------------------------------- jellyfin


class JF:
    def __init__(self):
        self.base = f"http://{E['IP_JELLYFIN']}:{E['PORT_JELLYFIN']}"
        self.token = keys().get("JF_KEY") or keys().get("JF_TOKEN") or ""

    def hdr(self, token=None):
        tok = token if token is not None else self.token
        h = 'MediaBrowser Client="pg-harness", Device="pg-runner", DeviceId="pg-harness-0001", Version="1.0.0"'
        if tok:
            h += f', Token="{tok}"'
        return {"Authorization": h}

    def req(self, method, path, body=None, timeout=60, ok=(200, 204), token=None):
        code, data = http(method, self.base + path, body, self.hdr(token), timeout)
        if code not in ok:
            raise RuntimeError(f"jellyfin {method} {path}: HTTP {code}: {str(data)[:400]}")
        return data

    def ready(self):
        code, data = http("GET", self.base + "/System/Info/Public", timeout=5)
        return code == 200 and isinstance(data, dict)

    def login(self):
        k = keys()
        data = self.req(
            "POST",
            "/Users/AuthenticateByName",
            {"Username": k["JF_USER"], "Pw": k["JF_PASS"]},
            ok=(200,),
            token="",
        )
        return data["AccessToken"]

    def find(self, name):
        q = urllib.parse.urlencode(
            {"Recursive": "true", "IncludeItemTypes": "Episode,Movie", "Fields": "Path,MediaSources", "Limit": "500"}
        )
        items = self.req("GET", f"/Items?{q}").get("Items", [])
        for it in items:
            if name.lower() in (it.get("Path") or "").lower() or name.lower() == (it.get("Name") or "").lower():
                return it
        raise SystemExit(f"jellyfin: no item matching {name!r} among {len(items)}")

    def task_state(self, key="RefreshLibrary"):
        for t in self.req("GET", "/ScheduledTasks"):
            if t.get("Key") == key:
                return t.get("State")
        return None


def setup_jellyfin():
    j = JF()
    wait_for(j.ready, "jellyfin", 300)
    info = http("GET", j.base + "/System/Info/Public")[1]
    say(f"jellyfin: version {info.get('Version')}, wizard done: {info.get('StartupWizardCompleted')}")
    k = keys()
    if not info.get("StartupWizardCompleted"):
        j.req("POST", "/Startup/Configuration", {"UICulture": "en-US", "MetadataCountryCode": "US", "PreferredMetadataLanguage": "en"}, token="")
        j.req("GET", "/Startup/User", token="")
        j.req("POST", "/Startup/User", {"Name": k["JF_USER"], "Password": k["JF_PASS"]}, token="")
        try:
            j.req("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False}, token="")
        except RuntimeError as exc:
            say(f"jellyfin: remote access step: {exc}")
        j.req("POST", "/Startup/Complete", token="")
    token = j.login()
    j.token = token
    if not keys().get("JF_KEY"):
        j.req("POST", "/Auth/Keys?app=pg-harness")
        for item in j.req("GET", "/Auth/Keys").get("Items", []):
            if item.get("AppName") == "pg-harness":
                save_key("JF_KEY", item["AccessToken"])
        j.token = keys()["JF_KEY"]
    enc = j.req("GET", "/System/Configuration/encoding")
    enc["TranscodingTempPath"] = "/transcode"
    enc["EnableThrottling"] = False
    j.req("POST", "/System/Configuration/encoding", enc)
    existing = {f.get("Name") for f in j.req("GET", "/Library/VirtualFolders")}
    opts = {
        "LibraryOptions": {
            "EnableRealtimeMonitor": True,
            "EnableChapterImageExtraction": False,
            "ExtractChapterImagesDuringLibraryScan": False,
            "EnableTrickplayImageExtraction": False,
            "ExtractTrickplayImagesDuringLibraryScan": False,
            "SaveLocalMetadata": False,
            "EnableInternetProviders": False,
        }
    }
    for name, ctype, path in (("Shows", "tvshows", "/data/tv"), ("Movies", "movies", "/data/movies")):
        if name in existing:
            continue
        q = urllib.parse.urlencode({"name": name, "collectionType": ctype, "paths": path, "refreshLibrary": "false"})
        j.req("POST", f"/Library/VirtualFolders?{q}", opts)
        say(f"jellyfin: library {name} -> {path}")
    jf_scan(wait=600)
    n = j.req("GET", "/Items?Recursive=true&IncludeItemTypes=Episode,Movie&Limit=1").get("TotalRecordCount")
    say(f"jellyfin: {n} episodes and movies in the library")


def jf_scan(wait=0):
    j = JF()
    j.req("POST", "/Library/Refresh")
    say("jellyfin: library scan started")
    if not wait:
        return
    time.sleep(3)
    wait_for(lambda: j.task_state() != "Running", "the Jellyfin scan", wait, 3)
    say("jellyfin: library scan finished")


def jf_play(name, seconds=20, report=False, transcode=True):
    j = JF()
    item = j.find(name)
    try:
        j.token = j.login()  # play as the user, like a person in a client app
    except Exception as exc:  # noqa: BLE001 - fall back to the API key
        say(f"jellyfin: login failed, playing with the API key: {exc}")
    iid = item["Id"]
    session = "pg" + secrets.token_hex(6)
    if report:
        try:
            j.req("POST", "/Sessions/Playing", {"ItemId": iid, "PlaySessionId": session, "PlayMethod": "Transcode" if transcode else "DirectStream", "PositionTicks": 0, "CanSeek": True})
        except RuntimeError as exc:
            say(f"jellyfin: playing report: {exc}")
    if transcode:
        q = {
            "static": "false",
            "container": "mkv",
            "videoCodec": "h264",
            "audioCodec": "aac",
            "videoBitRate": "160000",
            "audioBitRate": "64000",
            "maxWidth": "256",
            "mediaSourceId": iid,
            "playSessionId": session,
            "deviceId": "pg-harness-0001",
        }
    else:
        q = {"static": "true", "mediaSourceId": iid, "playSessionId": session, "deviceId": "pg-harness-0001"}
    url = f"{j.base}/Videos/{iid}/stream.mkv?{urllib.parse.urlencode(q)}"
    say(f"jellyfin: playing {item.get('Path')} ({'transcode' if transcode else 'direct'}) for up to {seconds}s")
    got = 0
    status = "?"
    start = time.time()
    try:
        req = urllib.request.Request(url, headers=j.hdr())
        with urllib.request.urlopen(req, timeout=max(30, seconds)) as r:
            status = r.status
            while time.time() - start < seconds:
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if report and int(time.time() - start) % 10 == 0:
                    pass
                time.sleep(0.05)
    except urllib.error.HTTPError as exc:
        status = exc.code
    except Exception as exc:  # noqa: BLE001 - the failure is what the scenario wants to see
        status = f"error: {exc}"
    say(f"jellyfin: stream ended: status {status}, {got} bytes in {time.time() - start:.1f}s")
    if report:
        try:
            j.req("POST", "/Sessions/Playing/Stopped", {"ItemId": iid, "PlaySessionId": session, "PositionTicks": int((time.time() - start) * 1e7)})
        except RuntimeError as exc:
            say(f"jellyfin: stopped report: {exc}")
    try:
        j.req("DELETE", f"/Videos/ActiveEncodings?deviceId=pg-harness-0001&playSessionId={session}")
    except Exception:  # noqa: BLE001
        pass
    return status


def jf_encoding(pairs):
    j = JF()
    enc = j.req("GET", "/System/Configuration/encoding")
    for p in pairs:
        k, v = p.split("=", 1)
        if v in ("true", "false"):
            v = v == "true"
        elif v.isdigit():
            v = int(v)
        enc[k] = v
    j.req("POST", "/System/Configuration/encoding", enc)
    say(f"jellyfin: encoding settings changed: {', '.join(pairs)}")


# ----------------------------------------------------------------- qbit


class QB:
    def __init__(self):
        self.base = f"http://{E['IP_GLUETUN']}:{E['PORT_QBIT']}/api/v2"
        self.cookie = None

    def req(self, method, path, form=None, timeout=20):
        h = {"Referer": self.base.rsplit("/api", 1)[0]}
        if self.cookie:
            h["Cookie"] = self.cookie
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        if data is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                sc = resp.headers.get("Set-Cookie")
                if sc:
                    self.cookie = sc.split(";")[0]
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def ensure_access(self):
        code, _ = self.req("GET", "/app/version")
        if code == 200:
            return
        out = subprocess.run(["docker", "logs", "pg-qbittorrent"], capture_output=True, text=True).stdout
        out += subprocess.run(["docker", "logs", "pg-qbittorrent"], capture_output=True, text=True).stderr
        m = re.findall(r"temporary password is provided for this session: (\S+)", out)
        if not m:
            raise RuntimeError(f"qbittorrent refused access (HTTP {code}) and printed no temporary password")
        code, body = self.req("POST", "/auth/login", {"username": "admin", "password": m[-1]})
        say(f"qbit: logged in with the session password: {code} {body}")
        self.prefs({"bypass_auth_subnet_whitelist_enabled": True, "bypass_auth_subnet_whitelist": f"{E['NET_LAN_SUBNET']}, 127.0.0.0/8"})

    def prefs(self, p):
        code, body = self.req("POST", "/app/setPreferences", {"json": json.dumps(p)})
        if code != 200:
            raise RuntimeError(f"qbit setPreferences: {code} {body}")

    def info(self):
        code, body = self.req("GET", "/torrents/info")
        if code != 200:
            raise RuntimeError(f"qbit torrents/info: {code} {body}")
        return json.loads(body)

    def both(self, new, old, form):
        code, body = self.req("POST", new, form)
        if code == 404:
            code, body = self.req("POST", old, form)
        return code, body


def setup_qbit():
    q = QB()
    wait_for(lambda: q.req("GET", "/app/version")[0] in (200, 401, 403), "qbittorrent", 300)
    q.ensure_access()
    q.prefs(
        {
            "dht": False,
            "pex": False,
            "lsd": False,
            "upnp": False,
            "save_path": "/data/downloads/complete",
            "temp_path_enabled": True,
            "temp_path": "/data/downloads/incomplete",
            "queueing_enabled": False,
            "preallocate_all": False,
            "announce_to_all_trackers": True,
        }
    )
    for cat in ("tv-sonarr", "radarr", "manual"):
        q.req("POST", "/torrents/createCategory", {"category": cat, "savePath": ""})
    code, ver = q.req("GET", "/app/version")
    say(f"qbit: ready, version {ver}")


def seeder_api(method, path, *args):
    cmd = ["docker", "exec", "pg-seeder", "curl", "-sS", "-m", "20", "-X", method]
    cmd += list(args)
    cmd.append(f"http://127.0.0.1:{E['PORT_QBIT']}/api/v2{path}")
    out = subprocess.run(cmd, capture_output=True, text=True)
    return out.returncode, out.stdout + out.stderr


def setup_seeder():
    wait_for(lambda: seeder_api("GET", "/app/version")[0] == 0 and "v" in seeder_api("GET", "/app/version")[1], "the seeder", 300)
    seeder_api("POST", "/app/setPreferences", "--data-urlencode", "json=" + json.dumps({"dht": False, "pex": False, "lsd": False, "upnp": False, "queueing_enabled": False}))
    for rel in catalogue.RELEASES:
        args = ["-F", f"torrents=@/torrents/{rel['name']}.torrent", "-F", "savepath=/seed"]
        if rel.get("seed_limit_kib"):
            args += ["-F", f"upLimit={rel['seed_limit_kib'] * 1024}"]
        rc, out = seeder_api("POST", "/torrents/add", *args)
        say(f"seeder: add {rel['name']}: {out.strip()[:80]}")

    def all_seeding():
        rc, out = seeder_api("GET", "/torrents/info")
        states = [t["state"] for t in json.loads(out)]
        return len(states) == len(catalogue.RELEASES) and all(s in ("uploading", "stalledUP", "queuedUP", "forcedUP") for s in states)

    wait_for(all_seeding, "the seeder to finish checking", 180, 3)
    say("seeder: seeding every release")


def seeder_toggle(name, start):
    h = release(name)["infohash"]
    for path in (("/torrents/start" if start else "/torrents/stop"), ("/torrents/resume" if start else "/torrents/pause")):
        rc, out = seeder_api("POST", path, "--data-urlencode", f"hashes={h}")
        if "Not Found" not in out:
            break
    say(f"seeder: {'started' if start else 'stopped'} {name}")


def qbit_add(name, category="manual"):
    q = QB()
    rel = release(name)
    url = f"http://{E['IP_INDEXER']}:{E['PORT_INDEXER']}/dl/{rel['name']}.torrent"
    code, body = q.req("POST", "/torrents/add", {"urls": url, "category": category})
    say(f"qbit: add {rel['name']}: HTTP {code} {body}")
    if code not in (200, 202):
        raise SystemExit(1)


def qbit_wait_state(name, states, limit=120):
    q = QB()
    rel = release(name)
    want = set(states.split(","))

    def ok():
        for t in q.info():
            if t["hash"] == rel["infohash"]:
                say(f"qbit: {rel['name']}: {t['state']} {t['progress'] * 100:.1f}% {t['dlspeed']} B/s")
                return t["state"] in want
        return False

    try:
        wait_for(ok, f"{rel['name']} to reach {states}", limit, 5)
    except SystemExit:
        qbit_diag(rel)
        raise


def qbit_diag(rel):
    """Print what a stuck torrent sees: its trackers, the tracker's log, the seeder's view."""
    q = QB()
    for path in (f"/torrents/trackers?hash={rel['infohash']}", f"/sync/torrentPeers?hash={rel['infohash']}&rid=0", "/app/preferences"):
        code, body = q.req("GET", path)
        say(f"diag qbit {path}: {code} {body[:1500]}")
    for cmd in (["docker", "logs", "--tail", "15", "pg-tracker"], ["docker", "exec", "pg-gluetun", "ip", "route"],
                ["docker", "exec", "pg-wg", "wg", "show"], ["docker", "exec", "pg-wg", "iptables", "-t", "nat", "-S"]):
        out = subprocess.run(cmd, capture_output=True, text=True)
        say(f"diag {' '.join(cmd)}: {(out.stdout + out.stderr)[-1500:]}")
    rc, out = seeder_api("GET", f"/torrents/trackers?hash={rel['infohash']}")
    say(f"diag seeder trackers: {out[:800]}")


# ------------------------------------------------------------------ main


def ready(app, limit=300):
    if app in ARRS:
        wait_for(Arr(app).ready, app, limit)
    elif app == "jellyfin":
        wait_for(JF().ready, app, limit)
    elif app == "bazarr":
        wait_for(Bazarr().ready, app, limit)
    elif app == "qbittorrent":
        wait_for(lambda: QB().req("GET", "/app/version", timeout=5)[0] == 200, app, limit)
    else:
        raise SystemExit(f"unknown app {app}")
    say(f"{app} is answering")


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd, rest = argv[1], argv[2:]
    if cmd == "keys":
        cmd_keys()
    elif cmd == "torrents":
        cmd_torrents()
    elif cmd == "setup":
        steps = rest or ["qbit", "seeder", "prowlarr", "sonarr", "radarr", "bazarr", "jellyfin"]
        for s in steps:
            say(f"setup: {s}")
            {
                "qbit": setup_qbit,
                "seeder": setup_seeder,
                "prowlarr": setup_prowlarr,
                "sonarr": setup_sonarr,
                "radarr": setup_radarr,
                "bazarr": setup_bazarr,
                "jellyfin": setup_jellyfin,
            }[s]()
    elif cmd == "ready":
        ready(rest[0], int(rest[1]) if len(rest) > 1 else 300)
    elif cmd == "jf":
        sub = rest[0]
        if sub == "scan":
            wait = int(rest[2]) if len(rest) > 2 and rest[1] == "--wait" else 0
            jf_scan(wait)
        elif sub == "play":
            name = rest[1]
            secs = int(rest[2]) if len(rest) > 2 and rest[2].isdigit() else 20
            status = jf_play(name, secs, report="--report" in rest, transcode="--direct" not in rest)
            if status != 200:
                sys.exit(1)
        elif sub == "refresh-library":
            j = JF()
            for f in j.req("GET", "/Library/VirtualFolders"):
                if f.get("Name") == rest[1]:
                    q = "MetadataRefreshMode=FullRefresh&ImageRefreshMode=Default&ReplaceAllMetadata=true&ReplaceAllImages=false"
                    j.req("POST", f"/Items/{f['ItemId']}/Refresh?{q}")
                    say(f"jellyfin: full refresh of library {rest[1]} started")
                    break
            else:
                sys.exit(f"no library {rest[1]}")
        elif sub == "login":
            j = JF()
            try:
                j.login()
                say("jellyfin: login ok")
            except Exception as exc:  # noqa: BLE001
                say(f"jellyfin: login failed: {exc}")
        elif sub == "encoding":
            jf_encoding(rest[1:])
        elif sub == "wait-up":
            wait_for(JF().ready, "jellyfin", int(rest[1]) if len(rest) > 1 else 300)
        else:
            sys.exit(f"unknown jf command {sub}")
    elif cmd == "arr":
        app, sub = rest[0], rest[1]
        a = Arr(app)
        if sub == "cmd":
            kw = {}
            for p in rest[3:]:
                k, v = p.split("=", 1)
                kw[k] = v
            a.command(rest[2], **kw)
        elif sub == "get":
            print(json.dumps(a.req("GET", rest[2]), indent=1))
        elif sub == "health":
            for h in a.req("GET", "/health"):
                say(f"{app} health: {h.get('type')}: {h.get('source')}: {h.get('message')}")
        elif sub == "rss":
            for ix in a.req("GET", "/indexer"):
                ix["enableRss"] = rest[2] == "on"
                a.req("PUT", f"/indexer/{ix['id']}?forceSave=true", ix)
            say(f"{app}: RSS {rest[2]} on every indexer")
        elif sub == "test-clients":
            code, data = http("POST", a.base + "/downloadclient/testall", headers={"X-Api-Key": a.key}, timeout=120)
            say(f"{app}: download client test: HTTP {code}: {str(data)[:300]}")
        elif sub == "test-indexers":
            code, data = http("POST", a.base + "/indexer/testall", headers={"X-Api-Key": a.key}, timeout=120)
            say(f"{app}: indexer test: HTTP {code}: {str(data)[:300]}")
        else:
            sys.exit(f"unknown arr command {sub}")
    elif cmd == "qbit":
        sub = rest[0]
        q = QB()
        if sub == "add":
            qbit_add(rest[1], rest[2] if len(rest) > 2 else "manual")
        elif sub == "stop-all":
            say(f"qbit: stop all: {q.both('/torrents/stop', '/torrents/pause', {'hashes': 'all'})}")
        elif sub == "start-all":
            say(f"qbit: start all: {q.both('/torrents/start', '/torrents/resume', {'hashes': 'all'})}")
        elif sub == "list":
            for t in q.info():
                say(f"qbit: {t['name']}: {t['state']} {t['progress'] * 100:.1f}%")
        elif sub == "wait-state":
            qbit_wait_state(rest[1], rest[2], int(rest[3]) if len(rest) > 3 else 120)
        else:
            sys.exit(f"unknown qbit command {sub}")
    elif cmd == "seeder":
        seeder_toggle(rest[1], rest[0] == "start")
    elif cmd == "bazarr":
        if rest[0] == "search":
            bazarr_search()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
