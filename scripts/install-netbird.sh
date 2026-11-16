#!/bin/sh
# Install NetBird static binary on a GL.iNet / OpenWrt travel router.
#
# Required env:
#   ROUTER_HOST, ROUTER_USER
# Optional:
#   ROUTER_PASSWORD, ROUTER_SSH_PORT
#   NETBIRD_VERSION   (default 0.83.1)
#   NETBIRD_ARCH      (default armv6 — runs on armv7l OpenWrt 21.02)
#
# The router's own curl often fails GitHub redirects; we download on this
# machine and pipe the binary over SSH (dropbear has no sftp-server).
set -eu
. "$(dirname "$0")/_common.sh"

need curl
need tar
need ssh
export_sshpass_env
require_env ROUTER_HOST
: "${ROUTER_USER:=root}"
: "${NETBIRD_VERSION:=0.83.1}"
: "${NETBIRD_ARCH:=armv6}"

TARBALL="netbird_${NETBIRD_VERSION}_linux_${NETBIRD_ARCH}.tar.gz"
URL="https://github.com/netbirdio/netbird/releases/download/v${NETBIRD_VERSION}/${TARBALL}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

log "Downloading ${URL}"
curl -fsSL -A 'Mozilla/5.0' -o "$TMP/$TARBALL" "$URL"

log "Extracting netbird binary"
tar -xzf "$TMP/$TARBALL" -C "$TMP" netbird
chmod +x "$TMP/netbird"

log "Checking binary arch (file)"
if command -v file >/dev/null 2>&1; then
  file "$TMP/netbird" >&2 || true
fi

log "Copying to router:/usr/sbin/netbird"
ssh_to_router 'cat > /tmp/netbird && chmod +x /tmp/netbird' < "$TMP/netbird"
ssh_to_router 'cp /tmp/netbird /usr/sbin/netbird && rm -f /tmp/netbird && /usr/sbin/netbird --version'

log "Done. Next: ./scripts/enrol.sh"
