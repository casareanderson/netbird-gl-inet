# Setup guide: NetBird on a GL.iNet travel router

Plain words, small scripts, no wizard. Works with an existing NetBird
management server (official or self-hosted).

## Prerequisites

- A self-hosted NetBird stack (management + signal + relay), or an account you
  can create setup keys on.
- A GL.iNet (or plain OpenWrt) travel router you can SSH into as `root`.
- From your laptop: `curl`, `ssh`, `sshpass` (optional), and Python 3.10+ for the MCP server.

**Never commit setup keys, admin passwords, or API tokens.** They belong in
environment variables or your password manager.

## CLI quick path

```sh
export ROUTER_HOST=192.168.1.5            # router's LAN/WAN IP as reachable from your PC
export ROUTER_USER=root
export ROUTER_PASSWORD='…'                # GL.iNet admin password (or use an SSH key)
export NETBIRD_MGMT_URL='https://nb.example.com:444'
export NETBIRD_SETUP_KEY='…'              # one-off key — consumed on first use

./scripts/install-netbird.sh
./scripts/enrol.sh
./scripts/configure-firewall.sh
./scripts/verify.sh
```

## What the install script does

`scripts/install-netbird.sh` downloads the correct static binary **on your
laptop** from the NetBird releases page and pipes it over SSH onto the
router. It does **not** download inside the router — the router's own curl
often fails GitHub redirects, and dropbear has no `sftp-server`, so we
push the binary over SSH instead.

The router receives `netbird v0.83.1 linux armv6` (static). This build is
compatible with OpenWrt 21.02 and works on `armv7l`.

- To pin a different release, set `NETBIRD_VERSION` (e.g. `0.83.1`). Pick it
  from the [netbird releases](https://github.com/netbirdio/netbird/releases)
  page — use the tarball named `netbird_<version>_linux_armv6.tar.gz`.
- To choose a different arch, set `NETBIRD_ARCH` (e.g. `arm64`). On an arm64
  device you need the `arm64` build, not the armv6 one.

## Enrol with a one-off setup key

`scripts/enrol.sh` calls `netbird up` with a setup key. The key is
consumed on first successful enrolment, so run it once. After that, you
can reuse the same key for future enrolments.

> **Tip:** If you use a management URL that speaks gRPC cleanly (CDN-fronted
> 443 may strip trailers → client loops forever), the enrol script handles
> this transparently. If you get stuck, check the router's logs:
> `/var/log/netbird.log` or `logread`.

## Persistence

`/var/lib/netbird` is on tmpfs. We symlink it to `/etc/netbird` so that
the config survives a reboot, and enable the procd init unit:

```sh
if [ ! -L /var/lib/netbird ] && [ ! -d /var/lib/netbird ]; then
  ln -sfn /etc/netbird /var/lib/netbird
fi
```

`netbird service install` writes a procd init script (`/etc/init.d/netbird`),
and `enrol.sh` enables it so the router remembers the state across reboots.
GL.iNet / OpenWrt uses procd, not systemd.

## Firewall: zone, forwardings, and `ip_forward`

`scripts/configure-firewall.sh` creates a `netbird` zone in `firewall`,
adds `lan ↔ netbird` forwardings in both directions, sets
`net.ipv4.ip_forward=1`, and restarts the firewall. The zone is
`proto none` with `device wt0` (so NetBird talks on a specific interface),
traffic is ACCEPT for input, output, and forward, and `masq=1` gives LAN
clients NAT to the mesh. That is why the firewall config in the script sets
`masq=1` on the zone — remove it if you would rather not NAT.

> **Caveat:** The `wt0` interface is the NetBird interface on the router.
> If the router is using a different interface name for the WireGuard
> tunnel (e.g. `wg0` instead of `wt0`), you'll need to adjust the
> firewall config accordingly.

## Segmented policies

Policies are **segmented**, not flat All → All:

- A peer only in `All` can be *reached by* privileged groups, but may not
  *initiate* to them.
- The travel router is placed in a group that has an outbound policy
  (e.g. `infra-admin` → `All` — pick names to match your topology).
- LAN host resources (e.g. `192.168.1.120/32`) are reached by routing peer
  + a policy that allows the appropriate group.

For your own setup, pick group names that match your topology.

## Verifying the API quirks

The NetBird API has two well-known quirks that will trip up scripts:

1. **`PUT /groups/{id}`** requires `name` **and** `peers` as **ID string
   arrays** (not objects like `{"id": "…"}`). Missing `name` → 422.

2. **`PUT /policies/{id}`**: `sources` / `destinations` must be **arrays of
   ID strings** (`["id1","id2"]`), **not** objects `{"id":"…"}` (objects →
   `400` cannot parse JSON request).

## Tested on

- GL-A1300 · OpenWrt 21.02.2 · `armv7l` · NetBird client **0.83.1** (linux/armv6 static)
- Self-hosted management behind HTTPS with gRPC on a non-443 port

Other GL.iNet travel routers on similar OpenWrt should work; arm64 builds
need a different binary tarball (see install script).

## Licence

MIT — see [LICENSE](LICENSE).
