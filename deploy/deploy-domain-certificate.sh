#!/bin/sh
# Certbot deploy hook; installed by root only after the first successful issuance.
# This targets only our independent acceptance project, never OpenClaw or DSM.
set -eu
umask 027
expected=/etc/letsencrypt/live/registry.example.com
test "$(id -u)" = 0 || { echo 'Run as root' >&2; exit 1; }
test "${RENEWED_LINEAGE:-}" = "$expected" || exit 0
project=/opt/synology-docker-mini-proxy
test -f "$project/compose.yaml"
test -d "$project/tls"
# Verify the pair and hostname before publishing anything. Never print key material.
openssl x509 -in "$expected/fullchain.pem" -checkend 86400 -noout >/dev/null
openssl x509 -in "$expected/fullchain.pem" -checkhost registry.example.com -noout >/dev/null
openssl verify -CAfile /etc/ssl/certs/ca-certificates.crt \
    -untrusted "$expected/chain.pem" -verify_hostname registry.example.com "$expected/cert.pem" >/dev/null
cert_public=$(openssl x509 -in "$expected/fullchain.pem" -pubkey -noout | openssl sha256)
key_public=$(openssl pkey -in "$expected/privkey.pem" -pubout | openssl sha256)
test "$cert_public" = "$key_public"
generation=$(mktemp -d "$project/tls/issued-XXXXXXXX")
chown root:65532 "$generation"
chmod 750 "$generation"
install -o root -g 65532 -m 644 "$expected/fullchain.pem" "$generation/fullchain.pem"
install -o root -g 65532 -m 640 "$expected/privkey.pem" "$generation/privkey.pem"
link="$generation.link"
ln -s "$(basename "$generation")" "$link"
# Swap the pair through one directory symlink; both files remain on the same mount.
mv -Tf "$link" "$project/tls/current"
if [ "${INSTALL_ONLY:-0}" != 1 ]; then
    docker compose -p synology-docker-mini-proxy -f "$project/compose.yaml" restart registry-proxy
    attempt=0
    until docker exec synology-docker-mini-proxy-registry-proxy-1 python healthcheck.py; do
        attempt=$((attempt + 1))
        test "$attempt" -lt 15 || { echo 'Registry health check failed after certificate deployment' >&2; exit 1; }
        sleep 1
    done
fi
