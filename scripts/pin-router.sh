#!/bin/sh
# Pin the router's SSH host key so every other script (and the MCP server)
# connects with StrictHostKeyChecking=yes instead of trusting whoever answers.
#
# Usage:
#   ./scripts/pin-router.sh                         # interactive: shows fingerprints, asks you to confirm
#   ./scripts/pin-router.sh --fingerprint SHA256:…  # interactive, pin only the key with this fingerprint
#   ./scripts/pin-router.sh --yes --fingerprint SHA256:…   # non-interactive (CI / automation)
#
# Required env: ROUTER_HOST
# Optional:     ROUTER_SSH_PORT (default 22)
#               ROUTER_KNOWN_HOSTS (default ${XDG_CONFIG_HOME:-$HOME/.config}/netbird-gl-inet/known_hosts)
#
# Do this on a link you trust (laptop on the router's own LAN/Wi-Fi, not hotel
# Wi-Fi), and compare the fingerprint with what the router itself reports on
# its console / LuCI / GL.iNet admin terminal:
#     dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key
# (or dropbear_rsa_host_key / dropbear_ecdsa_host_key). Checking it over the
# same unverified SSH connection proves nothing.
set -eu
# shellcheck source=scripts/_common.sh
. "$(dirname "$0")/_common.sh"

YES=0
WANT_FP=''
while [ $# -gt 0 ]; do
  case $1 in
    --yes) YES=1 ;;
    --fingerprint) [ $# -ge 2 ] || die "--fingerprint needs a value"; WANT_FP="$2"; shift ;;
    --fingerprint=*) WANT_FP="${1#--fingerprint=}" ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
  shift
done

need ssh-keyscan
need ssh-keygen
require_env ROUTER_HOST
: "${ROUTER_SSH_PORT:=22}"
case $ROUTER_SSH_PORT in ''|*[!0-9]*) die "ROUTER_SSH_PORT must be a number" ;; esac
case $ROUTER_HOST in -*|*[!A-Za-z0-9.:_-]*) die "ROUTER_HOST contains unexpected characters" ;; esac
if [ -n "$WANT_FP" ]; then
  case $WANT_FP in SHA256:?*) ;; *) die "--fingerprint must look like SHA256:…" ;; esac
fi

if [ "$YES" = 1 ] && [ -z "$WANT_FP" ]; then
  die "--yes requires --fingerprint SHA256:… (the fingerprint you verified on the router's console)"
fi
if [ "$YES" != 1 ] && ! [ -t 0 ]; then
  die "stdin is not a terminal. Run interactively, or pass --yes --fingerprint SHA256:… after verifying the fingerprint on the router's console."
fi

KH="$(router_known_hosts)"
PATTERN="$(router_host_pattern)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

log "Scanning host keys of ${PATTERN} ..."
ssh-keyscan -T 8 -p "$ROUTER_SSH_PORT" -t ed25519,ecdsa,rsa "$ROUTER_HOST" 2>/dev/null \
  | grep -v '^#' \
  | awk -v h="$PATTERN" 'NF >= 3 { print h, $2, $3 }' > "$TMP/scan" || true
[ -s "$TMP/scan" ] || die "ssh-keyscan returned no host keys for $PATTERN"

# Keep one line per key, with its fingerprint.
: > "$TMP/selected"
FOUND=0
while IFS= read -r line; do
  [ -n "$line" ] || continue
  printf '%s\n' "$line" > "$TMP/one"
  fp="$(ssh-keygen -l -E sha256 -f "$TMP/one" | awk '{print $2}')"
  type="$(printf '%s\n' "$line" | awk '{print $2}')"
  printf '  %-22s %s\n' "$type" "$fp" >&2
  if [ -z "$WANT_FP" ] || [ "$fp" = "$WANT_FP" ]; then
    printf '%s\n' "$line" >> "$TMP/selected"
    FOUND=1
  fi
done < "$TMP/scan"

if [ "$FOUND" != 1 ]; then
  die "none of the scanned keys matches $WANT_FP — possible man-in-the-middle, or the wrong host. Nothing written."
fi

if [ "$YES" != 1 ]; then
  cat >&2 <<MSG

Compare the fingerprint(s) above with what the router reports on its own
console (serial/LuCI/GL.iNet admin terminal, or SSH over a link you trust):

    dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key

Only continue if they match exactly.
MSG
  [ -z "$WANT_FP" ] || log "Only the key with fingerprint $WANT_FP will be pinned."
  printf 'Type "yes" to pin these keys for %s in %s: ' "$PATTERN" "$KH" >&2
  IFS= read -r answer || answer=''
  [ "$answer" = "yes" ] || die "not confirmed — nothing written"
fi

umask 077
mkdir -p "$(dirname "$KH")"
if [ -f "$KH" ]; then
  # Replace any previous pin for this host/port.
  ssh-keygen -R "$PATTERN" -f "$KH" >/dev/null 2>&1 || true
  rm -f "$KH.old"
fi
cat "$TMP/selected" >> "$KH"
chmod 600 "$KH"
log "Pinned $(wc -l < "$TMP/selected" | tr -d ' ') key(s) for $PATTERN in $KH"
