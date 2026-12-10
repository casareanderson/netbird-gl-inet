#!/bin/sh
# Install NetBird static binary on a GL.iNet / OpenWrt travel router.
#
# Required env:
#   ROUTER_HOST, ROUTER_USER
# Optional:
#   ROUTER_PASSWORD, ROUTER_SSH_PORT, ROUTER_KNOWN_HOSTS
#   NETBIRD_VERSION   (default 0.83.1)
#   NETBIRD_ARCH      (default armv6 — runs on armv7l OpenWrt 21.02)
#   NETBIRD_CHECKSUMS_FILE (default netbird_<version>_checksums.txt — the
#                     goreleaser checksums asset of the same release)
#   NETBIRD_SHA256    optional extra pin: expected sha256 of the tarball,
#                     obtained out of band. Must match too if set.
#
# The tarball's sha256 is checked against the release's checksums file before
# anything is extracted or copied; a mismatch or a missing entry aborts.
# (Both files come from the same GitHub release, so this catches corruption
# and tampering in transit/mirrors, not a compromised release. Use
# NETBIRD_SHA256 for an independent pin.)
#
# The router's own curl often fails GitHub redirects; we download on this
# machine and pipe the binary over SSH (dropbear has no sftp-server).
set -eu
# shellcheck source=scripts/_common.sh
. "$(dirname "$0")/_common.sh"

need curl
need tar
need ssh
export_sshpass_env
require_env ROUTER_HOST
: "${ROUTER_USER:=root}"
: "${NETBIRD_VERSION:=0.83.1}"
: "${NETBIRD_ARCH:=armv6}"
require_router_pin   # fail before downloading if the router is not pinned

case $NETBIRD_VERSION in ''|*[!0-9A-Za-z.-]*) die "bad NETBIRD_VERSION" ;; esac
case $NETBIRD_ARCH in ''|*[!0-9A-Za-z_]*) die "bad NETBIRD_ARCH" ;; esac

TARBALL="netbird_${NETBIRD_VERSION}_linux_${NETBIRD_ARCH}.tar.gz"
CHECKSUMS="${NETBIRD_CHECKSUMS_FILE:-netbird_${NETBIRD_VERSION}_checksums.txt}"
case $CHECKSUMS in ''|*/*|*[!0-9A-Za-z._-]*) die "bad NETBIRD_CHECKSUMS_FILE" ;; esac
BASE_URL="https://github.com/netbirdio/netbird/releases/download/v${NETBIRD_VERSION}"
URL="${BASE_URL}/${TARBALL}"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 -r "$1" | awk '{print $1}'
  else
    die "need sha256sum, shasum or openssl to verify the download"
  fi
}
lower() { printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]'; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

log "Downloading ${URL}"
curl -fsSL -A 'Mozilla/5.0' -o "$TMP/$TARBALL" "$URL"

log "Downloading ${BASE_URL}/${CHECKSUMS}"
curl -fsSL -A 'Mozilla/5.0' -o "$TMP/$CHECKSUMS" "${BASE_URL}/${CHECKSUMS}" \
  || die "could not download ${CHECKSUMS} — refusing to install an unverified binary"

log "Verifying sha256 of ${TARBALL}"
EXPECTED="$(awk -v f="$TARBALL" '$2 == f || $2 == "*" f {print $1}' "$TMP/$CHECKSUMS")"
[ -n "$EXPECTED" ] || die "no checksum for ${TARBALL} in ${CHECKSUMS} — refusing to install"
[ "$(printf '%s\n' "$EXPECTED" | wc -l | tr -d ' ')" = 1 ] \
  || die "several checksums for ${TARBALL} in ${CHECKSUMS} — refusing to install"
EXPECTED="$(lower "$EXPECTED")"
case $EXPECTED in
  *[!0-9a-f]*) die "malformed checksum for ${TARBALL} — refusing to install" ;;
esac
[ "${#EXPECTED}" -eq 64 ] || die "malformed checksum for ${TARBALL} — refusing to install"
ACTUAL="$(lower "$(sha256_of "$TMP/$TARBALL")")"
if [ "$ACTUAL" != "$EXPECTED" ]; then
  die "sha256 mismatch for ${TARBALL}: expected ${EXPECTED}, got ${ACTUAL} — refusing to install"
fi
if [ -n "${NETBIRD_SHA256:-}" ] && [ "$(lower "$NETBIRD_SHA256")" != "$ACTUAL" ]; then
  die "sha256 of ${TARBALL} does not match NETBIRD_SHA256 — refusing to install"
fi
log "sha256 OK: ${ACTUAL}"

log "Extracting netbird binary"
tar -xzf "$TMP/$TARBALL" -C "$TMP" netbird
chmod +x "$TMP/netbird"

log "Checking binary arch (file)"
if command -v file >/dev/null 2>&1; then
  file "$TMP/netbird" >&2 || true
fi

log "Copying to router:/usr/sbin/netbird"
ssh_to_router 'cat > /tmp/netbird && chmod +x /tmp/netbird' < "$TMP/netbird"
ssh_to_router 'cp /tmp/netbird /usr/sbin/netbird && rm -f /tmp/netbird && /usr/sbin/netbird --version' </dev/null

log "Done. Next: ./scripts/enrol.sh"
