# MCP server: NetBird API + guarded router SSH

An [MCP](https://modelcontextprotocol.io) server that gives a Claude / opencode
agent two things:

1. **NetBird management API tools** — peers, groups, policies, networks.
2. **Guarded SSH tools** for a GL.iNet / OpenWrt travel router.

**Read-only by default.** Write tools are not registered (the client never
sees them) unless you set `NETBIRD_MCP_ALLOW_WRITE=1`. Read tools carry the
MCP annotation `readOnlyHint: true`; write tools carry `destructiveHint: true`.

## Install

```sh
cd mcp
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Requires Python 3.10+. `requirements.txt` is a hash-pinned lock generated from `requirements.in`;
to change a dependency, edit `requirements.in` and rerun the `uv pip compile` command at the top of the lock.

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
| `ROUTER_KNOWN_HOSTS` | Pinned router host key file (create with `scripts/pin-router.sh`) | `${XDG_CONFIG_HOME:-~/.config}/netbird-gl-inet/known_hosts` |
| `NETBIRD_MCP_ALLOW_WRITE` | `1` to expose the write tools | `0` |
| `ROUTER_ALLOW_WRITE` | `1` (together with `NETBIRD_MCP_ALLOW_WRITE=1`) to expose `router_exec_write` | `0` |

SSH to the router always uses `StrictHostKeyChecking=yes` against
`ROUTER_KNOWN_HOSTS`. With no pin, router tools return an error telling you to
run `scripts/pin-router.sh`.

## Tools

### NetBird

| Tool | What it does |
|---|---|
| `netbird_list_peers` / `netbird_get_peer` | List peers / one peer by id |
| `netbird_list_groups` / `netbird_get_group` | List groups / one group by id |
| `netbird_add_peer_to_group` *(write)* | Add a peer — PUTs the group back (`name` + `peers` id arrays; missing `name` → 422) |
| `netbird_remove_peer_from_group` *(write)* | Remove a peer — same republish shape |
| `netbird_list_policies` / `netbird_get_policy` | List policies / one policy by id |
| `netbird_update_policy_rules` *(write)* | Update policy rules. `sources`/`destinations` must be **arrays of ID strings**, not objects |
| `netbird_list_networks` | Networks + resources (best-effort) |

*(write)* tools exist only with `NETBIRD_MCP_ALLOW_WRITE=1`. They change who
can reach what on the mesh — keep human approval on for them in your client.

### Router SSH

| Tool | What it does |
|---|---|
| `router_exec` | Run a **read-only** command from a per-command argv allowlist. |
| `router_exec_write` *(write)* | **Root shell on the router.** Only with `NETBIRD_MCP_ALLOW_WRITE=1` **and** `ROUTER_ALLOW_WRITE=1`. |

`router_exec` rejects any shell metacharacter, quote, glob or newline, splits
the command with `shlex`, and checks the argv against a rule for its first
word. The validated argv is re-quoted before it is sent. Allowed:

| Command | Allowed forms |
|---|---|
| `netbird` | `status [-d\|--detail\|--json\|--yaml\|--ipv4]`, `--version`, `version` |
| `ip` | `[-4\|-6\|-br\|-s\|-d\|-c] addr\|route\|link\|neigh\|rule [show\|list] [dev IF\|IF\|table T]`, `ip route get ADDR` (no add/del/set/flush/...) |
| `uci` | `[-q] show network\|firewall\|netbird[.section[.option]]` (not `wireless`, not bare `uci show`) |
| `cat` | exactly one of `/proc/sys/net/ipv4/ip_forward`, `/etc/os-release`, `/etc/config/{network,firewall,netbird}`, `/tmp/netbird*.log`, `/var/log/netbird*.log` |
| `ping` | `-c N(1-10) [-W N] [-4\|-6] HOST` |
| `wget` | `-q --spider [-T N] http(s)://URL` (reachability only, never `-O`) |
| `logread` | no args, `-e PATTERN`, `-l N` (no `-f`) |
| `tail` / `wc` | `tail [-n N] LOG`, `wc -l LOG` for NetBird logs only |
| `dmesg` | no flags (`-c` would clear the buffer) |
| `ps`, `ls`, `uname`, `df`, `free`, `uptime`, `hostname`, `netstat`, `ss` | read-only flags only (`hostname NAME`, `ss -K` are refused) |

Output of `uci show` and `cat /etc/config/*` has `password`, `key`,
`private_key`, `psk`, ... values replaced by `<redacted>`.

`router_exec_write` keeps a tiny denylist (`reboot`, `mkfs`, ...) as an
**accident guard only** — it is trivially bypassed (e.g. `/sbin/rebo''ot`)
and is not a security control. Treat the tool as a root shell: enable it only
for an interactive session where a human approves each command, then turn it
off again.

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
  python3 server.py          # read-only; add NETBIRD_MCP_ALLOW_WRITE=1 only when needed
```

It speaks the MCP **stdio** transport, which is what the config examples assume.

## Tests

```sh
pip install pytest
python -m pytest mcp -q     # from the repo root; no network needed
```