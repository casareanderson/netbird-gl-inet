#!/bin/sh
# OpenWrt firewall: zone "wt0/netbird" + lan↔netbird forwarding + ip_forward.
# Safe to re-run (idempotent). Takes a backup first.
#
# Required env: ROUTER_HOST, ROUTER_USER
# Optional: ROUTER_PASSWORD, ROUTER_SSH_PORT, ROUTER_KNOWN_HOSTS
#           ROUTER_ZONE_INPUT  ACCEPT (default, backwards compatible) | REJECT | DROP
#             Policy for traffic from mesh peers TO THE ROUTER ITSELF (LuCI,
#             SSH, DNS ...). ACCEPT means every peer that a NetBird policy lets
#             reach the router can hit its admin services. REJECT is
#             recommended; add explicit traffic rules for what you need
#             (see docs/setup.md, "Firewall"). When set, it is also applied
#             to an existing netbird zone. Forwarding LAN<->mesh is unaffected.
set -eu
# shellcheck source=scripts/_common.sh
. "$(dirname "$0")/_common.sh"

need ssh
export_sshpass_env
require_env ROUTER_HOST

STAMP="$(date +%Y%m%d)"
# ZONE_INPUT_SET is passed to the router by name (ssh_router_script), so shellcheck can't see it used.
# shellcheck disable=SC2034
if [ -n "${ROUTER_ZONE_INPUT:-}" ]; then ZONE_INPUT_SET=1; else ZONE_INPUT_SET=0; fi
ZONE_INPUT="${ROUTER_ZONE_INPUT:-ACCEPT}"
case $ZONE_INPUT in
  ACCEPT|REJECT|DROP) ;;
  *) die "ROUTER_ZONE_INPUT must be ACCEPT, REJECT or DROP" ;;
esac
log "Applying NetBird firewall config (backup suffix .bak-nb-${STAMP}, zone input=${ZONE_INPUT})"
if [ "$ZONE_INPUT" = ACCEPT ]; then
  log "NOTE: zone input=ACCEPT lets mesh peers reach the router's LuCI/SSH. Consider ROUTER_ZONE_INPUT=REJECT (docs/setup.md)."
fi

ssh_router_script STAMP ZONE_INPUT ZONE_INPUT_SET <<'REMOTE'
set -eu
STAMP="${STAMP:-$(date +%Y%m%d)}"

# Backups (once per stamp)
[ -f /etc/config/firewall ] && cp -n /etc/config/firewall "/etc/config/firewall.bak-nb-${STAMP}" 2>/dev/null || true
[ -f /etc/config/network ] && cp -n /etc/config/network "/etc/config/network.bak-nb-${STAMP}" 2>/dev/null || true

# 1) interface bound to NetBird's wt0 (do not manage wt0 in LuCI otherwise)
if ! uci -q get network.netbird >/dev/null; then
  uci set network.netbird=interface
  uci set network.netbird.proto=none
  uci set network.netbird.device=wt0
  uci commit network
  echo "iface: added network.netbird"
else
  echo "iface: exists"
fi

# 2) firewall zone
ZIDX=""
i=0
while uci -q get "firewall.@zone[$i]" >/dev/null 2>&1; do
  n="$(uci -q get "firewall.@zone[$i].name" || true)"
  if [ "$n" = "netbird" ]; then ZIDX="$i"; break; fi
  i=$((i + 1))
done
if [ -z "$ZIDX" ]; then
  uci add firewall zone >/dev/null
  ZIDX="$(uci show firewall | sed -n "s/firewall.@zone\[\([0-9]*\)\]=zone/\1/p" | tail -1)"
  uci set "firewall.@zone[$ZIDX].name=netbird"
  uci set "firewall.@zone[$ZIDX].input=$ZONE_INPUT"
  uci set "firewall.@zone[$ZIDX].output=ACCEPT"
  uci set "firewall.@zone[$ZIDX].forward=ACCEPT"
  uci set "firewall.@zone[$ZIDX].masq=1"
  uci add_list "firewall.@zone[$ZIDX].network=netbird"
  echo "zone: added index $ZIDX"
else
  echo "zone: exists index $ZIDX"
  if [ "$ZONE_INPUT_SET" = 1 ]; then
    uci set "firewall.@zone[$ZIDX].input=$ZONE_INPUT"
    echo "zone: input=$ZONE_INPUT"
  fi
fi

# 3) forwardings lan↔netbird
has_fwd() {
  src="$1"; dst="$2"
  i=0
  while uci -q get "firewall.@forwarding[$i]" >/dev/null 2>&1; do
    s="$(uci -q get "firewall.@forwarding[$i].src" || true)"
    d="$(uci -q get "firewall.@forwarding[$i].dest" || true)"
    [ "$s" = "$src" ] && [ "$d" = "$dst" ] && return 0
    i=$((i + 1))
  done
  return 1
}
if ! has_fwd lan netbird; then
  uci add firewall forwarding >/dev/null
  last="$(uci show firewall | sed -n "s/firewall.@forwarding\[\([0-9]*\)\]=forwarding/\1/p" | tail -1)"
  uci set "firewall.@forwarding[$last].src=lan"
  uci set "firewall.@forwarding[$last].dest=netbird"
  echo "fwd: lan→netbird ($last)"
fi
if ! has_fwd netbird lan; then
  uci add firewall forwarding >/dev/null
  last="$(uci show firewall | sed -n "s/firewall.@forwarding\[\([0-9]*\)\]=forwarding/\1/p" | tail -1)"
  uci set "firewall.@forwarding[$last].src=netbird"
  uci set "firewall.@forwarding[$last].dest=lan"
  echo "fwd: netbird→lan ($last)"
fi

uci commit firewall
uci commit network

# 4) IP forwarding
echo 1 > /proc/sys/net/ipv4/ip_forward
if ! grep -q '^net.ipv4.ip_forward' /etc/sysctl.conf 2>/dev/null; then
  echo 'net.ipv4.ip_forward=1' >> /etc/sysctl.conf
fi

# 5) reload — network first, then firewall (keep timeouts short on busybox)
/etc/init.d/network reload 2>/dev/null || true
sleep 1
# BusyBox may lack `timeout`; just restart (GL.iNet usually finishes quickly)
/etc/init.d/firewall restart >/dev/null 2>&1 || echo "firewall restart returned non-zero — check LuCI / logread" >&2
sleep 1

echo "--- verify ---"
uci -q get network.netbird || true
uci show firewall | grep -E 'netbird|forwarding\[' | head -30
echo "ip_forward=$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null || echo '?')"
REMOTE

log "Firewall config applied. Next: ./scripts/verify.sh"
