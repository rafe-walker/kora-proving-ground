#!/usr/bin/env bash
# Throwaway TLS material for the nginx scenarios, made at run time. Nothing
# here is a real secret: a fresh CA called "Proving Ground FAKE CA" and leaf
# certificates for pg-site.example.test, kept in /etc/nginx/pg-tls.
#
#   tls.sh ca
#   tls.sh leaf NAME DAYS              valid from now for DAYS days
#   tls.sh leaf-dated NAME START END   fixed dates (YYYYMMDDHHMMSSZ), e.g. expired
#   tls.sh destroy
set -euo pipefail

d=/etc/nginx/pg-tls
cn=pg-site.example.test
cmd=${1:?usage: tls.sh ca|leaf|leaf-dated|destroy}

csr() { # name
  openssl req -new -newkey rsa:2048 -nodes -keyout "$d/$1.key" -out "$d/$1.csr" \
    -subj "/O=Proving Ground FAKE/CN=$cn" 2>/dev/null
  printf 'subjectAltName=DNS:%s\n' "$cn" >"$d/$1.ext"
}

case $cmd in
ca)
  mkdir -p "$d/newcerts"
  chmod 700 "$d"
  openssl req -x509 -newkey rsa:2048 -nodes -keyout "$d/ca.key" -out "$d/ca.crt" -days 60 \
    -subj "/O=Proving Ground FAKE/CN=Proving Ground FAKE CA" 2>/dev/null
  : >"$d/index.txt"
  echo 1000 >"$d/serial"
  cat >"$d/ca.cnf" <<CNF
[ ca ]
default_ca = pg
[ pg ]
dir = $d
database = $d/index.txt
new_certs_dir = $d/newcerts
serial = $d/serial
default_md = sha256
policy = pg_policy
unique_subject = no
[ pg_policy ]
organizationName = supplied
commonName = supplied
[ pg_ext ]
subjectAltName = DNS:$cn
CNF
  ;;
leaf)
  name=${2:?name} days=${3:?days}
  csr "$name"
  openssl x509 -req -in "$d/$name.csr" -CA "$d/ca.crt" -CAkey "$d/ca.key" -CAcreateserial \
    -days "$days" -extfile "$d/$name.ext" -out "$d/$name.crt" 2>/dev/null
  ;;
leaf-dated)
  name=${2:?name} start=${3:?start} end=${4:?end}
  csr "$name"
  openssl ca -batch -notext -config "$d/ca.cnf" -cert "$d/ca.crt" -keyfile "$d/ca.key" \
    -extensions pg_ext -startdate "$start" -enddate "$end" \
    -in "$d/$name.csr" -out "$d/$name.crt" 2>/dev/null
  ;;
destroy)
  rm -rf "$d"
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
