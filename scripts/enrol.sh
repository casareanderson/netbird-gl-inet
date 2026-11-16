#!/bin/sh
# Enrol the router into NetBird with a one-off setup key.
#
# Required env:
#   ROUTER_HOST, ROUTER_USER, NETBIRD_MGMT_URL, NETBIRD_SETUP_KEY
# Optional:
#   ROUTER_PASSWORD, ROUTER_SSH_PORT
#
# NETBIRD_SETUP_KEY is consumed on first successful enrol.
# Prefer a management URL that speaks gRPC cleanly (avoid CDN-fronted 443
# if trailers get stripped — see docs/setup.md).
set -eu
. "$(dirname "$0")/_common.sh"

need ssh
export_sshpass_env
require_env ROUTER_HOST NETBIRD_MGMT_URL NETBIRD_SETUP_KEY
: "${ROUTER_USER:=root}"

log "Enrolling against ${NETBIRD_MGMT_URL}"
# Pass setup key via stdin-friendly env on the remote side; do not echo it.
ssh_to_router "NETBIRD_MGMT_URL='${NETBIRD_MGMT_URL}' NETBIRD_SETUP_KEY='${NETBIRD_SETUP_KEY}' sh -s" <<'REMOTE'
set -eu
command -v netbird >/dev/null 2>&1 || { echo "netbird binary missing — run install-netbird.sh first" >&2; exit 1; }

# Persist state off tmpfs if not already done
if [ ! -e /etc/netbird ]; then
  mkdir -p /etc/netbird
fi
if [ ! -L /var/lib/netbird ] && [ ! -d /var/lib/netbird ]; then
  ln -sfn /etc/netbird /var/lib/netbird
elif [ -d /var/lib/netbird ] && [ ! -L /var/lib/netbird ]; then
  # existing real dir on tmpfs — leave it; operator may migrate later
  :
fi

netbird up \
  --setup-key "$NETBIRD_SETUP_KEY" \
  --management-url "$NETBIRD_MGMT_URL" || true

# Enable procd unit if present
if [ -x /etc/init.d/netbird ]; then
  /etc/init.d/netbird enable 2>/dev/null || true
fi

# service install (writes unit) then enable — ignore if already there
netbird service install 2>/dev/null || true
netbird service start 2>/dev/null || true
if [ -x /etc/init.d/netbird ]; then
  /etc/init.d/netbird enable 2>/dev/null || true
fi

sleep 3
netbird status 2>&1 | sed -n '1,40p'
REMOTE

log "Enrol finished — check Management: Connected and a 100.x address above."
log "Next: ./scripts/configure-firewall.sh  (for LAN clients → mesh)"
log "Then: ./scripts/verify.sh"
