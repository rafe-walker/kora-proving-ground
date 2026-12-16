#!/usr/bin/env bash
# Shared settings for the media-stack target. Source this; do not run it.
# Every address is from a documentation range (RFC 5737); nothing is real.
# shellcheck disable=SC2034

PGM_HOME=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# Pinned images (tag, then the digest seen when the tag was pinned).
IMG_JELLYFIN=ghcr.io/jellyfin/jellyfin:12.4
IMG_SONARR=ghcr.io/linuxserver/sonarr:4.0.20.3014-ls9
IMG_RADARR=ghcr.io/linuxserver/radarr:7.0.3.10918-ls331
IMG_PROWLARR=ghcr.io/linuxserver/prowlarr:3.1.0.5799-ls172
IMG_BAZARR=ghcr.io/linuxserver/bazarr:v1.6.3-ls377
IMG_QBIT=ghcr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls494
IMG_WG=ghcr.io/linuxserver/wireguard:1.0.20260223-r0-ls133
IMG_GLUETUN=ghcr.io/qdm12/gluetun:v3.41.3
IMG_FLARE=ghcr.io/flaresolverr/flaresolverr:v3.5.2
IMG_PY=public.ecr.aws/docker/library/python:3.13-alpine

# The home LAN (a Docker bridge) and a stand-in for the internet (an internal
# bridge that only the VPN server container can reach).
NET_LAN=pg-media
NET_LAN_SUBNET=198.51.100.0/24
NET_LAN_GW=198.51.100.1
NET_INET=pg-inet
NET_INET_SUBNET=203.0.113.0/24
WG_TUNNEL_SUBNET=192.0.2.0
WG_PEER_ADDR=192.0.2.2/32

IP_WG=198.51.100.2
IP_GLUETUN=198.51.100.3
IP_JELLYFIN=198.51.100.4
IP_SONARR=198.51.100.5
IP_RADARR=198.51.100.6
IP_PROWLARR=198.51.100.7
IP_BAZARR=198.51.100.8
IP_FLARE=198.51.100.9
IP_META=198.51.100.10
IP_INDEXER=198.51.100.11
INET_WG=203.0.113.2
INET_TRACKER=203.0.113.10
INET_SEEDER=203.0.113.20

PORT_JELLYFIN=8096
PORT_SONARR=8989
PORT_RADARR=7878
PORT_PROWLARR=9696
PORT_BAZARR=6767
PORT_QBIT=8080
PORT_FLARE=8191
PORT_INDEXER=9117
PORT_TRACKER=6969

# Host paths. Library drives are loop files under PGM_LOOPS, mounted under PGM_MNT.
PGM_MNT=/mnt/pg-media
PGM_VAR=/var/tmp/pg-media
PGM_LOOPS=$PGM_VAR/loops
PGM_CFG=$PGM_VAR/config
PGM_STATE=$PGM_VAR/state
PGM_SEED=$PGM_VAR/seed
PGM_ASIDE=$PGM_VAR/aside
PGM_ENV=$PGM_STATE/keys.env
PGM_CA=$PGM_STATE/ca
PGM_POLL=$PGM_STATE/api-poll.jsonl

# Drives: name size_mb kind (dm = behind device-mapper, so it can fail or slow down).
PGM_DRIVES=("tv 448 dm" "movies 320 dm" "downloads 320 loop" "transcode 96 loop")

PUID=1000
PGID=1000

# Every container of the stack, in start order.
PGM_SERVICES=(pg-meta pg-indexer pg-tracker pg-seeder pg-wg pg-gluetun pg-qbittorrent
  pg-flaresolverr pg-prowlarr pg-sonarr pg-radarr pg-bazarr pg-jellyfin)

# Fixed fake catalogue: fictional titles, generated test patterns only.
SHOW1="Test Pattern Show"
SHOW1_TVDB=900001
SHOW2="Color Bar Chronicles"
SHOW2_TVDB=900002
SHOW3="Long Pattern Saga"
MOVIE1="Sine Wave Story"
MOVIE1_YEAR=2021
MOVIE1_TMDB=900101
MOVIE2="The Testcard Matter"
MOVIE2_YEAR=2019
MOVIE2_TMDB=900102

pgm_log() { printf '[pg-media %s] %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }

# Keys and tokens generated for this run (root only).
pgm_keys() {
  # shellcheck disable=SC1090
  [[ -f $PGM_ENV ]] && source "$PGM_ENV"
  return 0
}
