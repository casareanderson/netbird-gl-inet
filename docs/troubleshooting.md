# Troubleshooting: NetBird on a GL.iNet travel router

Plain words, small scripts, no wizard. This section covers common
problems you'll hit when putting NetBird on a GL.iNet or OpenWrt
travel router.

## Install script fails — curl can't reach GitHub

The router's own `curl` often fails GitHub redirects. The install script
downloads the binary on the **laptop** and pipes it over SSH (dropbear has
no `sftp-server`). If the laptop is also blocked, try downloading with
`curl -L` (follow redirects) or using `wget -O` instead of `curl -fsSL`.

> **Check:** Run `curl -fsSL -I https://github.com` from the laptop to
> confirm internet access. If the router's curl can't reach the Internet
> but the laptop can, the install will fail — the laptop is the one
> needed for this step.

## Enrol fails — management URL doesn't work

If the management URL (`NETBIRD_MGMT_URL`) doesn't reach the NetBird
API, the enrol script will fail with a connection error. Try:

- `ssh_to_router "curl -sk https://$NETBIRD_MGMT_URL/health"` — does
  it return 200?
- Check the router's DNS resolution: `nslookup nb.example.com` from the
  laptop.
- If you're behind a proxy, set `HTTP_PROXY`/`HTTPS_PROXY` for the laptop
  or disable it for the router.

## `netbird status` shows "Connected" but no peers

The status shows connected but no peers means the **network** isn't
visible yet. If the router has a LAN IP (e.g. `192.168.1.5`), devices
on the LAN may be blocking traffic to the mesh IP. Ensure:

1. The management URL is reachable (not blocked by firewall).
2. The `netbird` zone has `output` and `forward` ACCEPT (check the firewall
   config with `uci show firewall | grep netbird`). `input` may be REJECT if
   you set `ROUTER_ZONE_INPUT=REJECT` — that only affects traffic to the
   router itself.
3. Peers exist: `netbird peers` — if the list is empty, add peers.

## Firewall config fails — `uci add firewall zone` returns 409

The firewall config in `configure-firewall.sh` is **idempotent** — it
checks for an existing zone before adding one. If you see "409" errors,
the zone may already exist. This is not an error — just a redundant
re-run. Re-run the script.

## `ip_forward` is 0

`netbird` requires `net.ipv4.ip_forward=1`. Check with:

```sh
uci -q get network.netbird 2>/dev/null && echo "zone exists"
cat /proc/sys/net/ipv4/ip_forward
```

If `ip_forward` is 0, it may have been reset by a reboot. Re-run
`configure-firewall.sh` to ensure it's set.

## `netbird service start` fails — no systemd

The GL.iNet router uses BusyBox init, not systemd. The `netbird service
start` command may silently fail. After `netbird service install`,
check:

```sh
/etc/init.d/netbird status
```

If it's not running, try `netbird restart` instead of `start`.

## HTTP checks on `VERIFY_URLS` fail with "connection refused"

The `verify.sh` script does `wget` on the management URL. "Connection
refused" usually means the NetBird service is bound to a LAN IP only
and the router's firewall is blocking external connections. This is **not
a mesh fault** — the service is listening on a specific IP.

Try again from a machine on the same LAN as the router, or check that
the `netbird` zone's `output` is set to ACCEPT.

## 422 on `PUT /groups/{id}` — missing `name`

When adding a peer to a group via the MCP server, you must include the
`name` field. The API will return 422 if it's missing. Check that your
JSON body includes `"name": "…"` along with the peer IDs.

Example (correct):
```json
{"name": "travel-group", "peers": ["peer-id-1", "peer-id-2"]}
```

## 400 on `PUT /policies/{id}` — sources/destinations as objects

The NetBird API requires `sources` and `destinations` as **arrays of
ID strings**, not objects. Passing `{"id": "…"}` causes a 400 parse error.

Correct (as array):
```json
{"sources": ["source-id-1", "source-id-2"], "destinations": ["dest-id-1", "dest-id-2"]}
```

## `procd` unit doesn't exist on boot

If the router has a different init system (e.g. `init.d` only, no
systemd), the `netbird service install` may not write the proper
`procd` unit. This is handled by `netbird service install` which writes
a systemd-style unit. If you see a missing unit error, check that
`/etc/init.d/netbird` exists. If it doesn't, the `netbird service
install` may have failed earlier.

## Peer keeps disconnecting

If peers are dropping, the issue is likely:

1. **No `ip_forward`** — netbird needs `net.ipv4.ip_forward=1`.
2. **Firewall drops traffic** — the `netbird` zone must have `output` and
   `forward` `ACCEPT` (`input` only governs traffic to the router itself).
3. **MTU mismatch** — if the router's link is smaller than the MTU
   configured in NetBird, traffic is silently dropped. Check MTU with
   `cat /proc/net/if_inet6` or `ip link show wt0`.
4. **Router has no `ip_forward`** — add `echo 1 > /proc/sys/net/ipv4/ip_forward`
   (or re-run `configure-firewall.sh`).

## Router is unreachable via SSH

- `no pinned host key for the router` — run `./scripts/pin-router.sh` once
  (see docs/setup.md). The scripts and MCP server never fall back to
  trust-on-first-use.
- `Host key verification failed` / `REMOTE HOST IDENTIFICATION HAS CHANGED` —
  the router presented a different key than the pinned one. If you re-flashed
  or reset the router, check the new fingerprint on its console
  (`dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key`) and re-run
  `pin-router.sh`. If you did not, assume a man-in-the-middle and do not
  connect (and do not type the root password) from that network.
- Wrong host/port: the pin is per `ROUTER_HOST` and `ROUTER_SSH_PORT`. If the
  router's IP changed (e.g. DHCP), pin the new address too.

## NetBird API returns 403 or 401

This usually means the API token lacks `read` scope. Check your
organization's token creation settings and regenerate with `repo` +
`workflow` scopes. If you're using a personal token, make sure it has
`repo` scope (full read/write/push/PRs).
