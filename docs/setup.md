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

./scripts/pin-router.sh                   # once per router: pin its SSH host key
./scripts/install-netbird.sh
./scripts/enrol.sh
./scripts/configure-firewall.sh
./scripts/verify.sh
```

## Pin the router's SSH host key (once)

All scripts and the MCP server use `StrictHostKeyChecking=yes` with a pinned
known_hosts file (`ROUTER_KNOWN_HOSTS`, default
`${XDG_CONFIG_HOME:-~/.config}/netbird-gl-inet/known_hosts`). Create it with:

```sh
./scripts/pin-router.sh
```

It runs `ssh-keyscan`, prints the SHA256 fingerprints, and asks you to confirm
them against what the router itself reports. Do this on a link you trust — your
laptop on the router's own LAN/Wi-Fi, ideally at home, not hotel Wi-Fi — and
read the fingerprint on the router's console (GL.iNet admin panel terminal,
LuCI, serial, or an SSH session you already trust):

```sh
dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key
```

Non-interactive use (automation) needs both `--yes` and the fingerprint you
verified: `./scripts/pin-router.sh --yes --fingerprint SHA256:…`. If the
fingerprints don't match, nothing is written.

If a script later fails with a host key mismatch, **do not** re-pin blindly:
a re-flashed or reset router gets a new key, but so does a man-in-the-middle.
Re-pin only after checking the new fingerprint on the console.

## What the install script does

`scripts/install-netbird.sh` downloads the correct static binary **on your
laptop** from the NetBird releases page and pipes it over SSH onto the
router. It does **not** download inside the router — the router's own curl
often fails GitHub redirects, and dropbear has no `sftp-server`, so we
push the binary over SSH instead.

The router receives `netbird v0.83.1 linux armv6` (static). This build is
compatible with OpenWrt 21.02 and works on `armv7l`.

- Before anything is copied, the tarball's sha256 is checked against the
  release's checksums file (`netbird_<version>_checksums.txt`, override with
  `NETBIRD_CHECKSUMS_FILE`). A mismatch, a missing checksums file or a missing
  entry aborts the install. Both files come from the same GitHub release, so
  this catches corruption and tampering in transit, not a compromised release;
  for an independent pin set `NETBIRD_SHA256` to a value you obtained
  separately.
- To pin a different release, set `NETBIRD_VERSION` (e.g. `0.83.1`). Pick it
  from the [netbird releases](https://github.com/netbirdio/netbird/releases)
  page — use the tarball named `netbird_<version>_linux_armv6.tar.gz`.
- To choose a different arch, set `NETBIRD_ARCH` (e.g. `arm64`). On an arm64
  device you need the `arm64` build, not the armv6 one.

## Enrol with a one-off setup key

`scripts/enrol.sh` calls `netbird up` with a setup key. Create a **one-off**
key (usage limit 1, short expiry) in the NetBird dashboard: it is consumed on
the first successful enrolment and **cannot be reused** — for another router,
or to re-enrol after a reset, create a new one-off key. Avoid reusable keys:
anyone who obtains one can add peers to your mesh until it expires or is
revoked.

The key never appears on a command line: `enrol.sh` sends it over ssh stdin,
the router writes it to a mode-0600 `mktemp` file under `/tmp`, runs
`netbird up --setup-key-file <file>` (clients without that flag get it via the
`NB_SETUP_KEY` environment variable instead) and deletes the file. If
`netbird up` fails, `enrol.sh` now stops with an error instead of carrying on.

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
traffic is ACCEPT for output and forward, and `masq=1` gives LAN
clients NAT to the mesh. That is why the firewall config in the script sets
`masq=1` on the zone — remove it if you would rather not NAT.

**Input (traffic to the router itself).** For backwards compatibility the
zone defaults to `input=ACCEPT`. That means every mesh peer that a NetBird
policy allows to reach the router can talk to LuCI, the GL.iNet admin UI,
SSH and DNS on it. Recommended: run the script with
`ROUTER_ZONE_INPUT=REJECT` (also applied to an existing zone) and add explicit
rules only for what you need, e.g. SSH from your admin laptop's mesh IP:

```sh
uci add firewall rule
uci set firewall.@rule[-1].name='Allow-SSH-from-admin-peer'
uci set firewall.@rule[-1].src='netbird'
uci set firewall.@rule[-1].src_ip='100.64.0.10'   # your admin peer
uci set firewall.@rule[-1].proto='tcp'
uci set firewall.@rule[-1].dest_port='22'
uci set firewall.@rule[-1].target='ACCEPT'
uci commit firewall && /etc/init.d/firewall restart
```

Keep a LAN session open while you change this. LAN ↔ mesh forwarding is not
affected by the zone's input policy. Also keep the NetBird policies that
include the router's group as narrow as possible.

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
