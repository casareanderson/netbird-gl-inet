# MCP server: NetBird API + guarded router SSH

An [MCP](https://modelcontextprotocol.io) server that gives a Claude / opencode
agent two things:

1. **NetBird management API tools** — peers, groups, policies, networks.
2. **Guarded SSH tools** for a GL.iNet / OpenWrt travel router — **read-only by
   default**, writes off unless you explicitly enable them.

## Install

```sh
cd mcp
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Requires Python 3.10+.

## Environment (never commit these)

All configuration is read from environment variables — there is nothing secret
in the config files.

| Variable | Meaning | Default |
|---|---|---|
| `NETBIRD_API_URL` | Your management API base, e.g. `https://nb.example.com:444/api` | `https://api.netbird.io` |
| `NETBIRD_API_TOKEN` | Management API token (dashboard → API tokens) | — |
| `ROUTER_HOST` | Router address reachable from this machine | — |
| `ROUTER_USER` | SSH user | `root` |
| `ROUTER_PASSWORD` | Optional — prefer an SSH key / agent | — |
| `ROUTER_SSH_PORT` | SSH port | `22` |
| `ROUTER_ALLOW_WRITE` | `1` to permit router writes | `0` |

## Tools

### NetBird

| Tool | What it does |
|---|---|
| `netbird_list_peers` / `netbird_get_peer` | List peers / one peer by id |
| `netbird_list_groups` / `netbird_get_group` | List groups / one group by id |
| `netbird_add_peer_to_group` | Add a peer — PUTs the group back (`name` + `peers` id arrays; missing `name` → 422) |
| `netbird_remove_peer_from_group` | Remove a peer — same republish shape |
| `netbird_list_policies` / `netbird_get_policy` | List policies / one policy by id |
| `netbird_update_policy_rules` | Update policy rules. `sources`/`destinations` must be **arrays of ID strings**, not objects |
| `netbird_list_networks` | Networks + resources (best-effort) |

### Router SSH

| Tool | What it does |
|---|---|
| `router_exec` | Run a **read-only** command (allowlist). Writes and shell metacharacters are blocked. |
| `router_exec_write` | Run a command with write permission — **only** when `ROUTER_ALLOW_WRITE=1`. |

The read-only allowlist covers: `netbird status`/`peers`, `ip addr`/`route`/
`link`, `uci show`, `ip_forward`, `ping -c`, `wget -q -O /dev/null`, `logread`,
`ps`, `ls`, `df -h`, `free`, `uptime` and a few others.

**For router changes, prefer `scripts/`** — the agent prompts to use them rather
than firing raw writes through the tool.

## Config examples

Wire it into a client:

- **Claude Desktop / Code:** `config.example.claude.json`
- **opencode:** `config.example.opencode.json`

Copy the relevant file to your client's config, replace the booleans/URLs with
your real values, and put secrets in environment variables (most clients read
`env` from the config — but keep the long-lived token out of version control).

## Run

```sh
NETBIRD_API_URL=... NETBIRD_API_TOKEN=... ROUTER_HOST=... \
  ROUTER_ALLOW_WRITE=0 \
  python3 server.py
```

It speaks the MCP **stdio** transport, which is what the config examples assume.