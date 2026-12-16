#!/usr/bin/env python3
"""Stand-ins for the internet services a home media server talks to.

Runs inside a python container on the runner, one role per container:

  fakenet.py meta      HTTPS :443  metadata for Sonarr (skyhook) and Radarr, and a
                                   subtitle site for Bazarr (mode file: ok|down)
  fakenet.py indexer   HTTP :9117  a Torznab indexer for Prowlarr, plus .torrent files
  fakenet.py tracker   HTTP :6969  a BitTorrent HTTP tracker; HTTP :80 a plain "ok"
                                   (Gluetun's health target, only reachable through the VPN)

Data lives in /srv/data (written by stack.sh): ca/, torrents/, releases.json,
subs.mode. Everything is synthetic; no request leaves the runner.
"""

import json
import os
import ssl
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalogue  # noqa: E402

DATA = "/srv/data"


class Base(BaseHTTPRequestHandler):
    server_version = "pg-fakenet/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stdout.write("%s - - [%s] %s\n" % (self.client_address[0], self.log_date_time_string(), fmt % args))
        sys.stdout.flush()

    def send(self, code, body=b"", ctype="application/json"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send(code, json.dumps(obj))

    def do_HEAD(self):
        self.do_GET()


# ---------------------------------------------------------------- meta (443)


def subs_mode():
    try:
        with open(os.path.join(DATA, "subs.mode"), encoding="utf-8") as fh:
            return fh.read().strip() or "ok"
    except OSError:
        return "ok"


class Meta(Base):
    def host(self):
        return (self.headers.get("Host") or "").split(":")[0].lower()

    def do_GET(self):
        host = self.host()
        path = urllib.parse.urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        if host == "skyhook.sonarr.tv":
            # /v1/tvdb/shows/en/<id>  and  /v1/tvdb/search/en/?term=
            if len(parts) >= 5 and parts[2] == "shows" and parts[4].isdigit():
                show = catalogue.show_json(int(parts[4]))
                return self.send_json(show) if show else self.send_json({"message": "not found"}, 404)
            if len(parts) >= 3 and parts[2] == "search":
                return self.send_json([])
            return self.send_json({"message": "not found"}, 404)
        if host == "api.radarr.video":
            # /v1/movie/<id>
            if len(parts) >= 3 and parts[1] == "movie" and parts[2].isdigit():
                movie = catalogue.movie_json(int(parts[2]))
                return self.send_json(movie) if movie else self.send_json({"message": "not found"}, 404)
            return self.send_json([])
        if host == "www.subtitlecat.com":
            if subs_mode() == "down":
                return self.send(503, "<html><body><h1>503 Service Unavailable</h1></body></html>", "text/html")
            # An empty result table: the search works and finds nothing.
            return self.send(200, '<html><body><table class="sub-table"><tbody></tbody></table></body></html>',
                             "text/html")
        return self.send_json({"message": "unknown host"}, 404)

    def do_POST(self):
        host = self.host()
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if host == "api.radarr.video" and self.path.startswith("/v1/movie/bulk"):
            try:
                ids = json.loads(body or b"[]")
            except ValueError:
                ids = []
            out = [m for m in (catalogue.movie_json(int(i)) for i in ids) if m]
            return self.send_json(out)
        return self.do_GET()


# ------------------------------------------------------------- indexer (9117)

CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<caps>
  <server title="PG Test Indexer"/>
  <limits max="100" default="50"/>
  <searching>
    <search available="yes" supportedParams="q"/>
    <tv-search available="yes" supportedParams="q,season,ep,tvdbid"/>
    <movie-search available="yes" supportedParams="q,tmdbid"/>
  </searching>
  <categories>
    <category id="2000" name="Movies"><subcat id="2040" name="Movies/HD"/></category>
    <category id="5000" name="TV"><subcat id="5040" name="TV/HD"/></category>
  </categories>
</caps>
"""


def releases():
    try:
        with open(os.path.join(DATA, "releases.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


class Indexer(Base):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if url.path.startswith("/dl/"):
            name = os.path.basename(url.path)
            path = os.path.join(DATA, "torrents", name)
            if not os.path.isfile(path):
                return self.send(404, "no such torrent", "text/plain")
            with open(path, "rb") as fh:
                return self.send(200, fh.read(), "application/x-bittorrent")
        if url.path.rstrip("/") not in ("/api", ""):
            return self.send(404, "not found", "text/plain")
        t = (q.get("t") or ["search"])[0]
        if t == "caps":
            return self.send(200, CAPS, "application/xml")
        term = (q.get("q") or [""])[0].lower().replace(".", " ")
        items = []
        host = self.headers.get("Host") or "198.51.100.11:9117"
        for rel in releases():
            if t == "tvsearch" and rel["kind"] != "tv":
                continue
            if t == "movie" and rel["kind"] != "movie":
                continue
            if term and not all(w in rel["name"].lower().replace(".", " ") for w in term.split()):
                continue
            cat = "5040" if rel["kind"] == "tv" else "2040"
            link = f"http://{host}/dl/{rel['name']}.torrent"
            extra = ""
            if rel["kind"] == "tv":
                extra = (
                    f'<torznab:attr name="tvdbid" value="{rel["tvdbId"]}"/>'
                    f'<torznab:attr name="season" value="{rel["season"]}"/>'
                    f'<torznab:attr name="episode" value="{rel["episode"]}"/>'
                )
            else:
                extra = f'<torznab:attr name="tmdbid" value="{rel["tmdbId"]}"/>'
            items.append(
                f"<item><title>{escape(rel['name'])}</title><guid>{escape(link)}</guid>"
                f"<link>{escape(link)}</link><pubDate>{time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime(time.time() - 3600))}</pubDate>"
                f"<size>{rel['size']}</size><category>{cat}</category>"
                f'<enclosure url="{escape(link)}" length="{rel["size"]}" type="application/x-bittorrent"/>'
                f'<torznab:attr name="category" value="{cat}"/><torznab:attr name="seeders" value="1"/>'
                f'<torznab:attr name="peers" value="1"/><torznab:attr name="infohash" value="{rel["infohash"]}"/>'
                f"{extra}</item>"
            )
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:torznab="http://torznab.com/schemas/2015/feed">'
            "<channel><title>PG Test Indexer</title>" + "".join(items) + "</channel></rss>"
        )
        return self.send(200, body, "application/rss+xml")


# ------------------------------------------------------------- tracker (6969)

PEERS = {}  # info_hash -> {(ip, port): (last_seen, left)}
LOCK = threading.Lock()
INTERVAL = 30
# libtorrent re-announces far less often than the interval asks (its own minimum
# applies), so a peer is kept until it says "stopped" or is silent this long.
PEER_TTL = 1800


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
        out = b"d"
        for k in sorted(obj):
            out += bencode(k) + bencode(obj[k])
        return out + b"e"
    raise TypeError(type(obj))


class Tracker(Base):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path != "/announce":
            return self.send(200, "ok\n", "text/plain")
        q = urllib.parse.parse_qs(url.query, encoding="latin-1")
        try:
            info_hash = q["info_hash"][0].encode("latin-1")
            port = int(q["port"][0])
        except (KeyError, ValueError):
            return self.send(200, bencode({"failure reason": "bad announce"}), "text/plain")
        left = int((q.get("left") or ["0"])[0])
        event = (q.get("event") or [""])[0]
        ip = self.client_address[0]
        now = time.time()
        with LOCK:
            swarm = PEERS.setdefault(info_hash, {})
            for key in [k for k, v in swarm.items() if now - v[0] > PEER_TTL]:
                del swarm[key]
            if event == "stopped":
                swarm.pop((ip, port), None)
            else:
                swarm[(ip, port)] = (now, left)
            others = [k for k in swarm if k != (ip, port)]
            seeds = sum(1 for v in swarm.values() if v[1] == 0)
        compact = b"".join(bytes(int(x) for x in k[0].split(".")) + k[1].to_bytes(2, "big") for k in others)
        body = bencode(
            {
                "interval": INTERVAL,
                "min interval": 5,
                "complete": seeds,
                "incomplete": len(swarm) - seeds,
                "peers": compact,
            }
        )
        return self.send(200, body, "text/plain")


class Health(Base):
    def do_GET(self):
        return self.send(200, "ok\n", "text/plain")


def serve(handler, port, tls=False):
    srv = ThreadingHTTPServer(("0.0.0.0", port), handler)
    srv.daemon_threads = True
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(DATA, "ca", "server.pem"), os.path.join(DATA, "ca", "server.key"))
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"pg-fakenet: {handler.__name__.lower()} listening on :{port}{' (tls)' if tls else ''}", flush=True)
    return threading.Thread(target=srv.serve_forever, daemon=True)


def main():
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    threads = []
    if role == "meta":
        threads.append(serve(Meta, 443, tls=True))
    elif role == "indexer":
        threads.append(serve(Indexer, 9117))
    elif role == "tracker":
        threads.append(serve(Tracker, 6969))
        threads.append(serve(Health, 80))
    else:
        sys.exit("usage: fakenet.py meta|indexer|tracker")
    for t in threads:
        t.start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
