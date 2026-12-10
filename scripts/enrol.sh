#!/bin/sh
# Enrol the router into NetBird with a one-off setup key.
#
# Required env:
#   ROUTER_HOST, ROUTER_USER, NETBIRD_MGMT_URL, NETBIRD_SETUP_KEY
# Optional:
#   ROUTER_PASSWORD, ROUTER_SSH_PORT, ROUTER_KNOWN_HOSTS
#
# Use a ONE-OFF setup key: it is consumed by the first successful enrolment.
# Prefer a management URL that speaks gRPC cleanly (avoid CDN-fronted 443
# if trailers get stripped — see docs/setup.md).
#
# The setup key never appears in a command line (here or on the router):
# it travels on ssh's stdin, is written on the router to a mode-0600 mktemp
# file under /tmp, handed to `netbird up --setup-key-file` (or, on clients
# without that flag, the NB_SETUP_KEY environment variable), and deleted.
set -eu
# shellcheck source=scripts/_common.sh
. "$(dirname "$0")/_common.sh"

need ssh
export_sshpass_env
require_env ROUTER_HOST NETBIRD_MGMT_URL NETBIRD_SETUP_KEY
: "${ROUTER_USER:=root}"

case $NETBIRD_MGMT_URL in
  https://*|http://*) ;;
  *) die "NETBIRD_MGMT_URL must start with https:// (or http://)" ;;
esac

log "Enrolling against ${NETBIRD_MGMT_URL}"
ssh_router_script --secret NETBIRD_SETUP_KEY NETBIRD_MGMT_URL <<'REMOTE'
set -eu
trap 'rm -f "$NB_SECRET_FILE"' EXIT
trap 'exit 1' HUP INT TERM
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

# Keep the key off argv. --setup-key-file exists in current clients
# (client/cmd/root.go); older ones read NB_SETUP_KEY from the environment.
if netbird up --help 2>&1 </dev/null | grep -q -- '--setup-key-file'; then
  rc=0
  netbird up --setup-key-file "$NB_SECRET_FILE" \
    --management-url "$NETBIRD_MGMT_URL" </dev/null || rc=$?
else
  rc=0
  NB_SETUP_KEY="$(cat "$NB_SECRET_FILE")" netbird up \
    --management-url "$NETBIRD_MGMT_URL" </dev/null || rc=$?
fi
rm -f "$NB_SECRET_FILE"
if [ "$rc" -ne 0 ]; then
  echo "ERROR: netbird up failed (exit $rc). Check the setup key (one-off keys are" >&2
  echo "consumed / may be expired), the management URL, and logread." >&2
  exit "$rc"
fi

# service install (writes procd unit) then enable — ignore if already there
netbird service install </dev/null 2>/dev/null || true
netbird service start </dev/null 2>/dev/null || true
if [ -x /etc/init.d/netbird ]; then
  /etc/init.d/netbird enable 2>/dev/null || true
fi

sleep 3
netbird status </dev/null 2>&1 | sed -n '1,40p'
REMOTE

log "Enrol finished — check Management: Connected and a 100.x address above."
log "Next: ./scripts/configure-firewall.sh  (for LAN clients → mesh)"
log "Then: ./scripts/verify.sh"
