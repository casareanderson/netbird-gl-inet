# NetBird on a GL.iNet travel router

Enrol a GL.iNet router (tested: **GL-A1300**, OpenWrt 21.02 / armv7l) into a
**self-hosted NetBird** mesh so you can reach home systems while away — and so
devices on the travel Wi‑Fi can reach the mesh too.

Plain words, small scripts, no wizard. Works with an existing NetBird
management server (official or self-hosted).

## What you get

| Piece | Purpose |
|---|---|
| `scripts/pin-router.sh` | Pin the router's SSH host key (run once, on a trusted link) |
| `scripts/install-netbird.sh` | Put the right static binary on the router (sha256-verified) |
| `scripts/enrol.sh` | Join the mesh with a one-off setup key |
| `scripts/configure-firewall.sh` | OpenWrt zone + forwarding for `wt0` (LAN ↔ NetBird) |
| `scripts/verify.sh` | Status, ping, and HTTP checks from the router |
| `mcp/` | MCP server: NetBird API **and** guarded SSH to the router |

## Prerequisites

- A self-hosted NetBird stack (management + signal + relay), or an account you
  can create setup keys on
- A GL.iNet (or plain OpenWrt) travel router you can SSH into as `root`
- From your laptop: `curl`, `ssh`, `sshpass` (optional), and Python 3.10+ for the MCP

**Never commit setup keys, admin passwords, or API tokens.** They belong in
environment variables or your password manager.

## Quick path (CLI)

```sh
export ROUTER_HOST=192.168.1.5            # your router's LAN/WAN IP as reachable from your PC
export ROUTER_USER=root
export ROUTER_PASSWORD='…'                # GL.iNet admin password (or use an SSH key)
export NETBIRD_MGMT_URL='https://nb.example.com:444'
export NETBIRD_SETUP_KEY='…'              # one-off key — consumed on first use

./scripts/pin-router.sh                   # once: compare fingerprints with the router console
./scripts/install-netbird.sh
./scripts/enrol.sh
./scripts/configure-firewall.sh
./scripts/verify.sh
```

Full narrative, gotchas, and the API quirks we hit: **[docs/setup.md](docs/setup.md)**.

## Quick path (MCP)

Point Claude / opencode at the MCP server so the agent can drive NetBird
(groups, policies) and run **read-only** checks on the router:

- Claude Desktop / Claude Code: see [`mcp/config.example.claude.json`](mcp/config.example.claude.json)
- opencode: see [`mcp/config.example.opencode.json`](mcp/config.example.opencode.json)

```sh
cd mcp
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Required environment (never put these in the config file):

| Variable | Meaning |
|---|---|
| `NETBIRD_API_URL` | e.g. `http://127.0.0.1:8081/api` or your public API base |
| `NETBIRD_API_TOKEN` | Management API token (dashboard → API tokens) |
| `ROUTER_HOST` | Router address reachable from the machine running MCP |
| `ROUTER_USER` | Usually `root` |
| `ROUTER_PASSWORD` | *or* use SSH agent / key — password only if you must |

The MCP server is **read-only by default**: the NetBird write tools (group
membership, policy rules) are not even registered unless
`NETBIRD_MCP_ALLOW_WRITE=1`, and `router_exec_write` (a root shell) also needs
`ROUTER_ALLOW_WRITE=1`. Prefer the shell scripts for changes.

## Security

- **Router host key is pinned.** Every script and the MCP server connect with
  `StrictHostKeyChecking=yes` against `ROUTER_KNOWN_HOSTS` (default
  `${XDG_CONFIG_HOME:-~/.config}/netbird-gl-inet/known_hosts`). Create it once
  with `./scripts/pin-router.sh` on a link you trust, comparing the fingerprint
  with `dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key` on the
  router's console. Without a pin the scripts refuse to connect: on hotel
  Wi-Fi an unpinned SSH session (plus `sshpass`) hands the root password to
  whoever answers. If the key changes unexpectedly, stop and find out why.
- **Setup key never on a command line.** `enrol.sh` sends it over ssh stdin;
  on the router it is written to a mode-0600 temp file, passed with
  `netbird up --setup-key-file`, and deleted. Use one-off, short-expiry keys.
- **NetBird binary is verified.** `install-netbird.sh` checks the tarball's
  sha256 against the release's `netbird_<version>_checksums.txt` and refuses
  to install on a mismatch or a missing entry. Set `NETBIRD_SHA256` for an
  independent pin.
- **MCP is read-only by default** (see above). The read-only `router_exec`
  accepts only a per-command argv allowlist (no shell metacharacters), and
  redacts passwords/keys in config output. `router_exec_write` is a root shell:
  its denylist is an accident guard, not a control — use it only interactively.
- **Router exposure to the mesh.** By default the `netbird` firewall zone has
  `input=ACCEPT`, so any peer a NetBird policy lets reach the router can hit
  LuCI and SSH. Set `ROUTER_ZONE_INPUT=REJECT` for `configure-firewall.sh` and
  add explicit allow rules (see [docs/setup.md](docs/setup.md#firewall-zone-forwardings-and-ip_forward)).
- **Lost or stolen router:** follow [docs/lost-device.md](docs/lost-device.md).

## Mesh model (segmented, not flat All→All)

This project assumes policies are **segmented**:

- A peer only in `All` can be *reached by* privileged groups, but may not
  *initiate* to them.
- For “access home when away”, put the travel router in a group that has an
  outbound policy (e.g. `infra-admin` ↔ `All` — pick your own group names).
- For LAN host resources (e.g. `192.168.1.120/32`), use NetBird **network
  resources** routed via a subnet router, plus a policy that allows your group.

See the *Segmented policies* section of [docs/setup.md](docs/setup.md).

## Tested on

- GL-A1300 · OpenWrt 21.02.2 · `armv7l` · NetBird client **0.83.1** (linux/armv6 static)
- Self-hosted management behind HTTPS with gRPC on a non-443 port

Other GL.iNet travel routers on similar OpenWrt should work; arm64 builds need
a different binary tarball (see install script).

## Licence

MIT — see [LICENSE](LICENSE).
