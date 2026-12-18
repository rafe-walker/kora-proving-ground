#!/usr/bin/env bash
# The media stack on the runner: real containers wired like a home media server.
# Runs as root on the target. Scenario steps call it as /opt/pg/harness/payloads/media/stack.sh.
#
#   stack.sh up                      pull, build drives and media, start and configure everything
#   stack.sh down                    remove everything (best effort)
#   stack.sh collect DIR             add container and app logs to a bundle (after the collector stopped)
#   stack.sh run|start|stop|restart|recreate|rm SERVICE
#   stack.sh wait-healthy SERVICE [S]
#   stack.sh pull                    pull every pinned image again (the "update" of a maintenance run)
#   stack.sh drive NAME error|delay MS|linear|unmount|remount|fill [LEAVE_MB]|unfill
#   stack.sh leak-check              fail if any packet left the VPN container outside the tunnel
#   stack.sh pid SERVICE PROCESS     host pid of a process inside a container
#
# Every address is from a documentation range; every title and file is synthetic.
set -euo pipefail

# shellcheck source=env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env.sh"

MAPI=(python3 "$PGM_HOME/mapi.py")

# ---------------------------------------------------------------- images

images() {
  printf '%s\n' "$IMG_JELLYFIN" "$IMG_SONARR" "$IMG_RADARR" "$IMG_PROWLARR" "$IMG_BAZARR" \
    "$IMG_QBIT" "$IMG_WG" "$IMG_GLUETUN" "$IMG_FLARE" "$IMG_PY"
}

pull_all() {
  local img pids=() rc=0
  for img in $(images); do
    (
      # ghcr.io failed every pull for over a minute on 2026-12-17; back
      # off for about five minutes in all before giving up.
      for i in 1 2 3 4 5 6; do
        docker pull -q "$img" >/dev/null 2>&1 && exit 0
        sleep $((i * 15))
      done
      echo "could not pull $img" >&2
      exit 1
    ) &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p" || rc=1; done
  [[ $rc -eq 0 ]] || return 1
  images | while read -r img; do
    printf '%s %s\n' "$img" "$(docker image inspect --format '{{index .RepoDigests 0}}' "$img" 2>/dev/null || echo unknown)"
  done >"$PGM_STATE/images.txt"
}

# ---------------------------------------------------------------- drives

drive_img() { echo "$PGM_LOOPS/$1.img"; }
drive_loop() { losetup --associated "$(drive_img "$1")" | head -n1 | cut -d: -f1; }
drive_kind() {
  local d
  for d in "${PGM_DRIVES[@]}"; do
    read -r n _ k <<<"$d"
    [[ $n == "$1" ]] && echo "$k" && return 0
  done
  return 1
}
drive_dev() {
  if [[ $(drive_kind "$1") == dm ]]; then echo "/dev/mapper/pgm-$1"; else drive_loop "$1"; fi
}
dm_reload() { # name table
  dmsetup suspend --noflush "pgm-$1" 2>/dev/null || true
  dmsetup load "pgm-$1" --table "$2"
  dmsetup resume "pgm-$1"
}

drive_create() { # name size_mb kind
  local name=$1 size=$2 kind=$3 img loop dev
  img=$(drive_img "$name")
  truncate -s "${size}M" "$img"
  loop=$(losetup --find --show "$img")
  dev=$loop
  if [[ $kind == dm ]]; then
    dmsetup create "pgm-$name" --table "0 $((size * 2048)) linear $loop 0"
    dev=/dev/mapper/pgm-$name
  fi
  mkfs.ext4 -q -F -L "pgm-$name" "$dev"
  mkdir -p "$PGM_MNT/$name"
  mount "$dev" "$PGM_MNT/$name"
  chown "$PUID:$PGID" "$PGM_MNT/$name"
  pgm_log "drive $name: ${size} MB ext4 on $dev at $PGM_MNT/$name"
}

drives_up() {
  mkdir -p "$PGM_MNT" "$PGM_LOOPS"
  # A shared mount of its own, so mounts and unmounts below it reach the containers (rslave).
  if ! mountpoint -q "$PGM_MNT"; then
    mount --bind "$PGM_MNT" "$PGM_MNT"
    mount --make-rshared "$PGM_MNT"
  fi
  local d
  for d in "${PGM_DRIVES[@]}"; do
    # shellcheck disable=SC2086
    drive_create $d
  done
  mkdir -p "$PGM_MNT/downloads/complete" "$PGM_MNT/downloads/incomplete"
  chown -R "$PUID:$PGID" "$PGM_MNT/downloads"
}

need_dm_target() { # target module
  modprobe "dm_$1" 2>/dev/null && return 0
  pgm_log "dm_$1 is not available; installing linux-modules-extra"
  apt-get install -y -qq "linux-modules-extra-$(uname -r)" >/dev/null 2>&1 || true
  modprobe "dm_$1"
}

drive_op() { # name op [arg]
  local name=$1 op=$2 sectors loop mnt=$PGM_MNT/$1 dev
  case $op in
  error)
    sectors=$(blockdev --getsz "/dev/mapper/pgm-$name")
    dm_reload "$name" "0 $sectors error"
    pgm_log "drive $name: every I/O now fails (dm-error)"
    ;;
  delay)
    need_dm_target delay
    sectors=$(blockdev --getsz "/dev/mapper/pgm-$name")
    dm_reload "$name" "0 $sectors delay $(drive_loop "$name") 0 ${3:-500}"
    pgm_log "drive $name: every I/O now waits ${3:-500} ms (dm-delay)"
    ;;
  linear)
    sectors=$(blockdev --getsz "/dev/mapper/pgm-$name")
    dm_reload "$name" "0 $sectors linear $(drive_loop "$name") 0"
    pgm_log "drive $name: healthy table back (dm-linear)"
    ;;
  unmount)
    umount -l "$mnt"
    pgm_log "drive $name: unmounted from $mnt"
    ;;
  remount)
    dev=$(drive_dev "$name")
    mountpoint -q "$mnt" && umount -l "$mnt"
    mkdir -p "$mnt"
    e2fsck -fy "$dev" >/dev/null 2>&1 || true
    mount "$dev" "$mnt"
    chown "$PUID:$PGID" "$mnt"
    pgm_log "drive $name: mounted again at $mnt"
    ;;
  fill)
    # The filler sits in a root-owned folder, so an app that tidies its own
    # folder (Jellyfin cleans its transcode folder) cannot delete it.
    local leave=${3:-0} avail
    mkdir -p "$mnt/.pg-fill"
    chown root:root "$mnt/.pg-fill"
    chmod 755 "$mnt/.pg-fill"
    if [[ $leave -eq 0 ]]; then
      dd if=/dev/zero of="$mnt/.pg-fill/filler" bs=1M status=none 2>/dev/null || true
    else
      avail=$(df -B1 --output=avail "$mnt" | tail -n1)
      fallocate -l $((avail - leave * 1024 * 1024)) "$mnt/.pg-fill/filler"
    fi
    sync -f "$mnt" || true
    pgm_log "drive $name: filled, $(df -h --output=avail "$mnt" | tail -n1 | tr -d ' ') left"
    ;;
  unfill)
    rm -rf "$mnt/.pg-fill" "$mnt/.pg-filler"
    pgm_log "drive $name: filler removed"
    ;;
  *)
    echo "unknown drive op $op" >&2
    return 2
    ;;
  esac
}

drives_down() {
  local d name
  for d in "${PGM_DRIVES[@]}"; do
    read -r name _ _ <<<"$d"
    umount -l "$PGM_MNT/$name" 2>/dev/null || true
    dmsetup remove --force "pgm-$name" 2>/dev/null || true
    losetup -d "$(drive_loop "$name" 2>/dev/null)" 2>/dev/null || true
    rm -f "$(drive_img "$name")"
  done
  umount -l "$PGM_MNT" 2>/dev/null || true
}

# ----------------------------------------------------------------- media

gen_media() {
  # Test patterns made with the ffmpeg inside the pinned Jellyfin image.
  local list=$PGM_STATE/media-list.txt
  python3 - "$list" <<'PY'
import sys, os
sys.path.insert(0, os.environ["PGM_HOME"])
import catalogue as c
with open(sys.argv[1], "w") as fh:
    for rel, sec, br, hz in c.tv_files():
        fh.write(f"/data/tv/{rel}|{sec}|{br}|{hz}\n")
    for rel, sec, br, hz in c.movie_files():
        fh.write(f"/data/movies/{rel}|{sec}|{br}|{hz}\n")
    for i, r in enumerate(c.RELEASES):
        fh.write(f"/seed/{r['name']}/{r['name']}.mkv|{r['seconds']}|{r['bitrate']}|{700 + 30 * i}\n")
    fh.write(f"/data/tv/.pg-saga-source.mkv|20|200k|880\n")
PY
  mkdir -p "$PGM_SEED"
  chown "$PUID:$PGID" "$PGM_SEED"
  docker run --rm --log-driver none --user "$PUID:$PGID" --entrypoint /bin/bash \
    -v "$PGM_MNT:/data" -v "$PGM_SEED:/seed" -v "$list:/work/list.txt:ro" "$IMG_JELLYFIN" -c '
set -euo pipefail
ff=/usr/lib/jellyfin-ffmpeg/ffmpeg
[[ -x $ff ]] || ff=$(command -v ffmpeg)
while IFS="|" read -r out sec br hz; do
  mkdir -p "$(dirname "$out")"
  size=320x180; rate=15
  case $br in *M) size=1280x720; rate=25 ;; esac
  "$ff" -nostdin -hide_banner -loglevel error -y \
    -f lavfi -i "testsrc2=size=$size:rate=$rate:duration=$sec" \
    -f lavfi -i "sine=frequency=$hz:sample_rate=48000:duration=$sec" \
    -c:v libx264 -preset ultrafast -b:v "$br" -maxrate "$br" -bufsize "$br" -pix_fmt yuv420p \
    -c:a aac -b:a 64k -shortest -metadata title="$(basename "$out" .mkv)" "$out"
done < /work/list.txt
'
  # The long saga: copies of one short pattern, so a scan takes a while.
  python3 - <<'PY'
import os, shutil, sys
sys.path.insert(0, os.environ["PGM_HOME"])
import catalogue as c
src = "/mnt/pg-media/tv/.pg-saga-source.mkv"
s = c.SAGA
for season in range(1, s["seasons"] + 1):
    d = f"/mnt/pg-media/tv/{s['title']}/Season {season:02d}"
    os.makedirs(d, exist_ok=True)
    for ep in range(1, s["episodes"] + 1):
        shutil.copyfile(src, f"{d}/{s['title']} - S{season:02d}E{ep:02d}.mkv")
os.remove(src)
PY
  chown -R "$PUID:$PGID" "$PGM_MNT/tv" "$PGM_MNT/movies" "$PGM_SEED"
  pgm_log "media: $(find "$PGM_MNT/tv" "$PGM_MNT/movies" -name '*.mkv' | wc -l) library files, $(du -sh "$PGM_SEED" | cut -f1) to seed"
}

# ------------------------------------------------------- keys, TLS, configs

make_ca() {
  mkdir -p "$PGM_CA" "$PGM_STATE/fakenet/ca"
  (
    cd "$PGM_CA"
    openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj "/CN=PG Proving Ground Test CA" \
      -keyout ca.key -out ca.pem 2>/dev/null
    openssl req -newkey rsa:2048 -nodes -subj "/CN=pg-fakenet" -keyout server.key -out server.csr 2>/dev/null
    printf 'subjectAltName=DNS:skyhook.sonarr.tv,DNS:api.radarr.video,DNS:www.subtitlecat.com\n' >san.ext
    openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 3 \
      -extfile san.ext -out server.pem 2>/dev/null
    cat /etc/ssl/certs/ca-certificates.crt ca.pem >bundle.pem
    chmod 644 bundle.pem ca.pem server.pem
  )
  cp "$PGM_CA/server.pem" "$PGM_CA/server.key" "$PGM_STATE/fakenet/ca/"
  echo ok >"$PGM_STATE/fakenet/subs.mode"
}

arr_config() { # dir port name key
  mkdir -p "$1"
  cat >"$1/config.xml" <<XML
<Config>
  <BindAddress>*</BindAddress>
  <Port>$2</Port>
  <SslPort>$(($2 + 1000))</SslPort>
  <EnableSsl>False</EnableSsl>
  <LaunchBrowser>False</LaunchBrowser>
  <ApiKey>$4</ApiKey>
  <AuthenticationMethod>External</AuthenticationMethod>
  <AuthenticationRequired>DisabledForLocalAddresses</AuthenticationRequired>
  <Branch>main</Branch>
  <LogLevel>debug</LogLevel>
  <UrlBase></UrlBase>
  <InstanceName>$3</InstanceName>
  <UpdateMechanism>Docker</UpdateMechanism>
  <AnalyticsEnabled>False</AnalyticsEnabled>
</Config>
XML
}

qbit_config() { # dir whitelist
  mkdir -p "$1/qBittorrent"
  cat >"$1/qBittorrent/qBittorrent.conf" <<CONF
[LegalNotice]
Accepted=true

[BitTorrent]
Session\\AddTorrentStopped=false
Session\\DefaultSavePath=/data/downloads/complete
Session\\TempPath=/data/downloads/incomplete
Session\\TempPathEnabled=true
Session\\DHTEnabled=false
Session\\LSDEnabled=false
Session\\PeXEnabled=false
Session\\Port=6881
Session\\QueueingSystemEnabled=false
Session\\Preallocation=false

[Network]
PortForwardingEnabled=false

[Preferences]
General\\Locale=en
WebUI\\Address=*
WebUI\\Port=8080
WebUI\\Username=admin
WebUI\\LocalHostAuth=false
WebUI\\AuthSubnetWhitelistEnabled=true
WebUI\\AuthSubnetWhitelist=$2
WebUI\\HostHeaderValidation=false
WebUI\\CSRFProtection=false
CONF
}

write_configs() {
  pgm_keys
  arr_config "$PGM_CFG/sonarr" "$PORT_SONARR" Sonarr "$SONARR_KEY"
  arr_config "$PGM_CFG/radarr" "$PORT_RADARR" Radarr "$RADARR_KEY"
  arr_config "$PGM_CFG/prowlarr" "$PORT_PROWLARR" Prowlarr "$PROWLARR_KEY"
  qbit_config "$PGM_CFG/qbittorrent" "$NET_LAN_SUBNET, 127.0.0.0/8"
  qbit_config "$PGM_CFG/seeder" "127.0.0.0/8"
  mkdir -p "$PGM_CFG/bazarr/config" "$PGM_CFG/jellyfin/config" "$PGM_CFG/jellyfin/cache" "$PGM_CFG/wg"
  cat >"$PGM_CFG/bazarr/config/config.yaml" <<YAML
general:
  use_sonarr: true
  use_radarr: true
  enabled_providers:
  - subtitlecat
  serie_default_enabled: true
  serie_default_profile: 1
  movie_default_enabled: true
  movie_default_profile: 1
auth:
  apikey: $BAZARR_KEY
  type: null
sonarr:
  ip: $IP_SONARR
  port: $PORT_SONARR
  apikey: $SONARR_KEY
  base_url: /
radarr:
  ip: $IP_RADARR
  port: $PORT_RADARR
  apikey: $RADARR_KEY
  base_url: /
YAML
  chown -R "$PUID:$PGID" "$PGM_CFG"
}

gluetun_env() {
  local conf=$PGM_CFG/wg/peer_gluetun/peer_gluetun.conf i
  for i in $(seq 1 60); do
    [[ -s $conf ]] && break
    sleep 2
  done
  [[ -s $conf ]] || {
    echo "the WireGuard server never wrote the peer config" >&2
    return 1
  }
  val() { awk -F' = ' -v k="$1" '$1==k {print $2; exit}' "$conf"; }
  local addr
  addr=$(val Address)
  [[ $addr == */* ]] || addr=$addr/32
  umask 077
  cat >"$PGM_STATE/gluetun.env" <<ENV
VPN_SERVICE_PROVIDER=custom
VPN_TYPE=wireguard
WIREGUARD_ENDPOINT_IP=$IP_WG
WIREGUARD_ENDPOINT_PORT=51820
WIREGUARD_PUBLIC_KEY=$(val PublicKey)
WIREGUARD_PRIVATE_KEY=$(val PrivateKey)
WIREGUARD_PRESHARED_KEY=$(val PresharedKey)
WIREGUARD_ADDRESSES=$addr
HEALTH_SMALL_CHECK_TYPE=dns
HEALTH_TARGET_ADDRESSES=$INET_TRACKER:80
PUBLICIP_ENABLED=off
VERSION_INFORMATION=off
FIREWALL_VPN_INPUT_PORTS=6881
TZ=Etc/UTC
ENV
}

# -------------------------------------------------------------- services

ARGS=()
EXTRA_NET=""
svc_args() {
  local common=(--restart unless-stopped --log-driver journald --log-opt "tag={{.Name}}" -e TZ=Etc/UTC)
  local lsio=(-e "PUID=$PUID" -e "PGID=$PGID")
  local ca=(-v "$PGM_CA/bundle.pem:/etc/ssl/certs/ca-certificates.crt:ro" -e SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt)
  local media=(-v "$PGM_MNT:/data:rslave")
  local py=(-v "$PGM_HOME:/srv/pg:ro" -v "$PGM_STATE/fakenet:/srv/data:ro" "$IMG_PY" python3 -u /srv/pg/fakenet.py)
  local HC=()
  hc() { HC=(--health-cmd "$1" --health-interval 20s --health-timeout 5s --health-retries 3 --health-start-period 90s); }
  EXTRA_NET=""
  case $1 in
  pg-meta) ARGS=("${common[@]}" --network "$NET_LAN" --ip "$IP_META" "${py[@]}" meta) ;;
  pg-indexer) ARGS=("${common[@]}" --network "$NET_LAN" --ip "$IP_INDEXER" "${py[@]}" indexer) ;;
  pg-tracker) ARGS=("${common[@]}" --network "$NET_INET" --ip "$INET_TRACKER" "${py[@]}" tracker) ;;
  pg-seeder)
    ARGS=("${common[@]}" "${lsio[@]}" --network "$NET_INET" --ip "$INET_SEEDER" -e WEBUI_PORT=8080 -e TORRENTING_PORT=6881
      -v "$PGM_CFG/seeder:/config" -v "$PGM_SEED:/seed" -v "$PGM_STATE/fakenet/torrents:/torrents:ro" "$IMG_QBIT")
    ;;
  pg-wg)
    ARGS=("${common[@]}" "${lsio[@]}" --network "$NET_LAN" --ip "$IP_WG" --cap-add NET_ADMIN
      --sysctl net.ipv4.conf.all.src_valid_mark=1 --sysctl net.ipv4.ip_forward=1
      -e "SERVERURL=$IP_WG" -e SERVERPORT=51820 -e PEERS=gluetun -e PEERDNS=auto
      -e "INTERNAL_SUBNET=$WG_TUNNEL_SUBNET" -e ALLOWEDIPS=0.0.0.0/0 -e LOG_CONFS=false
      -v "$PGM_CFG/wg:/config" "$IMG_WG")
    EXTRA_NET="$NET_INET $INET_WG"
    ;;
  pg-gluetun)
    ARGS=("${common[@]}" --network "$NET_LAN" --ip "$IP_GLUETUN" --cap-add NET_ADMIN --device /dev/net/tun
      --env-file "$PGM_STATE/gluetun.env" "$IMG_GLUETUN")
    ;;
  pg-qbittorrent)
    hc "curl -fsS -o /dev/null http://127.0.0.1:8080/api/v2/app/version || exit 1"
    ARGS=("${common[@]}" "${lsio[@]}" --network container:pg-gluetun -e WEBUI_PORT=8080 -e TORRENTING_PORT=6881
      "${HC[@]}"
      -v "$PGM_CFG/qbittorrent:/config" "${media[@]}" "$IMG_QBIT")
    ;;
  pg-flaresolverr) ARGS=("${common[@]}" --network "$NET_LAN" --ip "$IP_FLARE" -e LOG_LEVEL=info "$IMG_FLARE") ;;
  pg-prowlarr)
    hc "curl -fsS -o /dev/null http://127.0.0.1:$PORT_PROWLARR/ping || exit 1"
    ARGS=("${common[@]}" "${lsio[@]}" --network "$NET_LAN" --ip "$IP_PROWLARR" "${HC[@]}"
      -v "$PGM_CFG/prowlarr:/config" "$IMG_PROWLARR")
    ;;
  pg-sonarr)
    hc "curl -fsS -o /dev/null http://127.0.0.1:$PORT_SONARR/ping || exit 1"
    ARGS=("${common[@]}" "${lsio[@]}" "${ca[@]}" --network "$NET_LAN" --ip "$IP_SONARR"
      --add-host "skyhook.sonarr.tv:$IP_META" "${HC[@]}"
      -v "$PGM_CFG/sonarr:/config" "${media[@]}" "$IMG_SONARR")
    ;;
  pg-radarr)
    hc "curl -fsS -o /dev/null http://127.0.0.1:$PORT_RADARR/ping || exit 1"
    ARGS=("${common[@]}" "${lsio[@]}" "${ca[@]}" --network "$NET_LAN" --ip "$IP_RADARR"
      --add-host "api.radarr.video:$IP_META" "${HC[@]}"
      -v "$PGM_CFG/radarr:/config" "${media[@]}" "$IMG_RADARR")
    ;;
  pg-bazarr)
    ARGS=("${common[@]}" "${lsio[@]}" "${ca[@]}" -e REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
      --network "$NET_LAN" --ip "$IP_BAZARR" --add-host "www.subtitlecat.com:$IP_META"
      -v "$PGM_CFG/bazarr:/config" "${media[@]}" "$IMG_BAZARR")
    ;;
  pg-jellyfin)
    ARGS=("${common[@]}" --network "$NET_LAN" --ip "$IP_JELLYFIN" --user "$PUID:$PGID"
      -v "$PGM_CFG/jellyfin/config:/config" -v "$PGM_CFG/jellyfin/cache:/cache"
      -v "$PGM_MNT:/data:ro,rslave" -v "$PGM_MNT/transcode:/transcode" "$IMG_JELLYFIN")
    ;;
  *)
    echo "unknown service $1" >&2
    return 2
    ;;
  esac
}

svc_run() { # create and start, replacing any old container of that name
  local name=$1
  svc_args "$name"
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker create --name "$name" "${ARGS[@]}" >/dev/null
  if [[ -n $EXTRA_NET ]]; then
    read -r net ip <<<"$EXTRA_NET"
    docker network connect --ip "$ip" "$net" "$name"
  fi
  docker start "$name" >/dev/null
  pgm_log "started $name"
}

wait_healthy() { # name [seconds]
  local i limit=${2:-180} st
  for i in $(seq 1 "$limit"); do
    st=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null || echo missing)
    [[ $st == healthy ]] && return 0
    sleep 1
  done
  pgm_log "$1 is $st after ${limit}s"
  return 1
}

networks_up() {
  docker network inspect "$NET_LAN" >/dev/null 2>&1 ||
    docker network create --driver bridge --subnet "$NET_LAN_SUBNET" --gateway "$NET_LAN_GW" \
      -o com.docker.network.bridge.name=pgm-lan0 "$NET_LAN" >/dev/null
  docker network inspect "$NET_INET" >/dev/null 2>&1 ||
    docker network create --driver bridge --internal --subnet "$NET_INET_SUBNET" \
      -o com.docker.network.bridge.name=pgm-inet0 "$NET_INET" >/dev/null
}

wan_if() { ip route show default | awk '{print $5; exit}'; }

leak_rules() {
  # Counting rules (no target) on the host: packets from the VPN container that
  # leave by the real interface or reach the fake internet without the tunnel.
  local chain=DOCKER-USER wan
  iptables -w -nL DOCKER-USER >/dev/null 2>&1 || chain=FORWARD
  wan=$(wan_if)
  iptables -w -I "$chain" 1 -s "$IP_GLUETUN" -o "$wan" -m comment --comment pgm-leak-wan
  iptables -w -I "$chain" 1 -s "$IP_GLUETUN" -o pgm-inet0 -m comment --comment pgm-leak-inet
  iptables -w -I "$chain" 1 -s "$IP_GLUETUN" -d "$IP_WG" -p udp --dport 51820 -m comment --comment pgm-tunnel
  echo "$chain $wan" >"$PGM_STATE/leak-chain"
  pgm_log "kill-switch counters on $chain (real interface $wan)"
}

leak_check() {
  local chain wan leak
  read -r chain wan <"$PGM_STATE/leak-chain"
  iptables -w -nvxL "$chain" | grep -E 'pgm-(leak|tunnel)' | tee "$PGM_STATE/killswitch-final.txt"
  leak=$(iptables -w -nvxL "$chain" | awk '/pgm-leak-/ {s += $1} END {print s + 0}')
  if [[ $leak -eq 0 ]]; then
    logger -t pg-leakcheck "kill switch held: 0 packets from the VPN container left outside the tunnel"
  else
    logger -p user.err -t pg-leakcheck "kill switch LEAK: $leak packets from the VPN container left outside the tunnel"
    return 1
  fi
}

poller_start() {
  setsid nohup python3 "$PGM_HOME/poller.py" "$PGM_POLL" >/dev/null 2>"$PGM_STATE/poller.err" </dev/null &
  echo $! >"$PGM_STATE/poller.pid"
}

poller_stop() {
  if [[ -f $PGM_STATE/poller.pid ]]; then
    kill "$(cat "$PGM_STATE/poller.pid")" 2>/dev/null || true
  fi
}

# ------------------------------------------------------------------- up

up() {
  local t0=$SECONDS
  mkdir -p "$PGM_VAR" "$PGM_CFG" "$PGM_STATE/fakenet/torrents" "$PGM_ASIDE"
  chmod 700 "$PGM_STATE"
  chmod 755 "$PGM_STATE/fakenet" "$PGM_STATE/fakenet/torrents"
  # Every container line must reach the journal: no rate limit on this throwaway runner.
  mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nRateLimitIntervalSec=0\nRateLimitBurst=0\n' >/etc/systemd/journald.conf.d/pg-media.conf
  systemctl restart systemd-journald
  modprobe br_netfilter 2>/dev/null || true
  sysctl -qw net.bridge.bridge-nf-call-iptables=1 2>/dev/null || true
  modprobe wireguard 2>/dev/null || true

  pgm_log "pulling the pinned images"
  pull_all
  pgm_log "images pulled ($((SECONDS - t0))s)"
  "${MAPI[@]}" keys
  make_ca
  write_configs
  drives_up
  export PGM_HOME
  gen_media
  "${MAPI[@]}" torrents
  networks_up
  pgm_log "media and drives ready ($((SECONDS - t0))s)"

  local s
  for s in pg-meta pg-indexer pg-tracker pg-seeder pg-wg; do svc_run "$s"; done
  gluetun_env
  svc_run pg-gluetun
  wait_healthy pg-gluetun 180 || {
    docker logs --tail 60 pg-gluetun >&2 || true
    return 1
  }
  leak_rules
  for s in pg-qbittorrent pg-flaresolverr pg-prowlarr pg-sonarr pg-radarr pg-bazarr pg-jellyfin; do svc_run "$s"; done
  "${MAPI[@]}" setup
  poller_start
  pgm_log "media stack up ($((SECONDS - t0))s)"
  docker ps --format '{{.Names}}\t{{.Status}}' >&2
}

down() {
  poller_stop
  local s
  for s in "${PGM_SERVICES[@]}"; do docker rm -f "$s" >/dev/null 2>&1 || true; done
  docker network rm "$NET_LAN" "$NET_INET" >/dev/null 2>&1 || true
  drives_down
}

container_pid() { # service process-pattern: a process in that container's pid namespace
  local cpid ns p
  cpid=$(docker inspect --format '{{.State.Pid}}' "$1")
  ns=$(readlink "/proc/$cpid/ns/pid")
  for p in $(pgrep -f "$2"); do
    if [[ $(readlink "/proc/$p/ns/pid" 2>/dev/null) == "$ns" ]]; then
      echo "$p"
      return 0
    fi
  done
  return 1
}

dump_state() {
  trap - ERR
  pgm_log "FAILED; container states and last log lines follow"
  docker ps -a --format '{{.Names}}\t{{.Status}}' >&2 || true
  local s
  for s in "${PGM_SERVICES[@]}"; do
    docker inspect "$s" >/dev/null 2>&1 || continue
    echo "----- $s" >&2
    docker logs --tail 40 "$s" 2>&1 | cut -c1-400 >&2 || true
  done
}

cmd=${1:-}
shift || true
case $cmd in
up)
  set -E
  trap dump_state ERR
  up
  ;;
down) down ;;
collect) python3 "$PGM_HOME/collect.py" "$1" ;;
run | recreate) svc_run "$1" ;;
start | stop | restart)
  docker "$cmd" "$1" >/dev/null
  pgm_log "$cmd $1"
  ;;
rm) docker rm -f "$1" >/dev/null ;;
wait-healthy) wait_healthy "$1" "${2:-180}" ;;
pull) pull_all ;;
drive) drive_op "$@" ;;
leak-check) leak_check ;;
pid) container_pid "$1" "$2" ;;
*)
  sed -n '2,16p' "$0" >&2
  exit 2
  ;;
esac
