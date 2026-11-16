#!/bin/sh
# Verify NetBird on the router: status, a few pings, optional HTTP checks.
#
# Required env: ROUTER_HOST, ROUTER_USER
# Optional:
#   ROUTER_PASSWORD, ROUTER_SSH_PORT
#   VERIFY_URLS   — space-separated URLs the router should fetch (http://…)
#   VERIFY_IPS    — space-separated mesh IPs to ping
set -eu
. "$(dirname "$0")/_common.sh"

need ssh
export_sshpass_env
require_env ROUTER_HOST
: "${VERIFY_URLS:=}"
: "${VERIFY_IPS:=}"

ssh_to_router "VERIFY_URLS='${VERIFY_URLS}' VERIFY_IPS='${VERIFY_IPS}' sh -s" <<'REMOTE'
set -eu
echo "=== netbird status ==="
if command -v netbird >/dev/null 2>&1; then
  netbird status 2>&1 | sed -n '1,50p'
else
  echo "netbird not installed"
  exit 1
fi

echo
echo "=== interface / forward ==="
ip -4 addr show wt0 2>/dev/null || echo "no wt0"
echo "ip_forward=$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null || echo '?')"
ip route 2>/dev/null | head -20

echo
echo "=== ping (VERIFY_IPS) ==="
if [ -n "$VERIFY_IPS" ]; then
  for ip in $VERIFY_IPS; do
    if ping -c 1 -W 2 "$ip" >/dev/null 2>&1; then
      echo "OK  $ip"
    else
      echo "FAIL $ip"
    fi
  done
else
  echo "(set VERIFY_IPS to test mesh reachability)"
fi

echo
echo "=== HTTP (VERIFY_URLS) ==="
if [ -n "$VERIFY_URLS" ]; then
  for url in $VERIFY_URLS; do
    if wget -q -T 5 -O /dev/null "$url" 2>/dev/null; then
      echo "OK  $url"
    else
      echo "FAIL $url   # connection refused often means the service binds a LAN IP only — try that address"
    fi
  done
else
  echo "(set VERIFY_URLS to test HTTP through the mesh)"
fi

echo
echo "=== quick tips ==="
echo "- Management/Signal must be Connected"
echo "- Peers count > 0 after a minute"
echo "- 'Connection refused' on 100.x usually = service not listening on that IP, not a mesh fault"
REMOTE
