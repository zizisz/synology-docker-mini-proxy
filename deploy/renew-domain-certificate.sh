#!/bin/sh
# This wrapper affects only our domain and this Certbot process.
set -eu
test "$(id -u)" = 0
exec /usr/local/libexec/synology-registry-certbot renew \
    --cert-name registry.example.com --non-interactive --quiet --no-random-sleep-on-renew \
    --no-directory-hooks --deploy-hook /usr/local/libexec/synology-registry-deploy-certificate
