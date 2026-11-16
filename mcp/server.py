#!/usr/bin/env python3
"""MCP server for NetBird + guarded SSH to a GL.iNet travel router.

Exposes two families of tools:

* ``netbird_*`` — talk to the NetBird management API (peers, groups,
  policies, networks/resources).
* ``router_*``  — run **read-only** commands on the router over SSH.
  Writes are blocked unless ``ROUTER_ALLOW_WRITE=1``.

Configuration comes from environment variables only — never from config files
and never committed:
    NETBIRD_API_URL    default https://api.netbird.io — set to your self-hosted
                       API base, e.g. https://nb.example.com:444/api
    NETBIRD_API_TOKEN  management API token (dashboard -> API tokens)
    ROUTER_HOST        router address reachable from this machine
    ROUTER_USER        default root
    ROUTER_PASSWORD    optional; prefer an SSH key or agent. Only used if set.
    ROUTER_SSH_PORT    default 22
    ROUTER_ALLOW_WRITE default 0 — set to 1 to permit writes on the router

Requires Python 3.10+. Install deps:  pip install -r requirements.txt
Run (stdio transport, used by Claude / opencode clients via config examples):
    NETBIRD_API_URL=... NETBIRD_API_TOKEN=... ROUTER_HOST=... python3 server.py
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.parse

import requests
from mcp.server.mcpserver import MCPServer

# ---------------------------------------------------------------------------
# Environment (never commit or hard-code these)
# ---------------------------------------------------------------------------

NETBIRD_API_URL = os.environ.get("NETBIRD_API_URL", "https://api.netbird.io").rstrip("/")
NETBIRD_API_BASE = NETBIRD_API_URL  # e.g. https://nb.example.com:444/api
NETBIRD_API_TOKEN = (os.environ.get("NETBIRD_API_TOKEN", "") or "").strip()
ROUTER_HOST = (os.environ.get("ROUTER_HOST", "") or "").strip()
ROUTER_USER = (os.environ.get("ROUTER_USER", "root") or "root").strip()
ROUTER_PASSWORD = os.environ.get("ROUTER_PASSWORD", "")
ROUTER_SSH_PORT = int(os.environ.get("ROUTER_SSH_PORT", "22") or 22)
ROUTER_ALLOW_WRITE = (os.environ.get("ROUTER_ALLOW_WRITE", "0") or "0").strip() == "1"

# ---------------------------------------------------------------------------
# NetBird API helpers
# ---------------------------------------------------------------------------


def _api(path: str, method: str = "GET", body: dict | None = None,
         params: dict | None = None) -> dict:
    """Call the NetBird management API and return a result dict."""
    if not NETBIRD_API_TOKEN:
        return {"ok": False, "error": "NETBIRD_API_TOKEN is not set"}
    url = NETBIRD_API_BASE.rstrip("/") + path
    headers = {
        "Authorization": f"Token {NETBIRD_API_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        if method == "GET":
            resp = requests.get(url, headers=headers, params=params, timeout=30)
        elif method == "POST":
            resp = requests.post(url, headers=headers, json=body, timeout=30)
        elif method == "PUT":
            resp = requests.put(url, headers=headers, json=body, timeout=30)
        elif method == "DELETE":
            resp = requests.delete(url, headers=headers, timeout=30)
        else:
            return {"ok": False, "error": f"unsupported method {method}"}
    except requests.RequestException as exc:
        return {"ok": False, "error": f"API request failed: {exc}"}

    try:
        payload = resp.json()
    except ValueError:
        payload = resp.text
    if resp.status_code in (200, 201, 202, 204):
        return {"ok": True, "data": payload if resp.status_code != 204 else {}}
    return {"ok": False, "error": f"HTTP {resp.status_code}: {payload}", "status": resp.status_code}


def _api_list(path: str) -> list:
    r = _api(path)
    if not r["ok"]:
        raise RuntimeError(r["error"])
    data = r["data"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key, val in data.items():
            if isinstance(val, list):
                return val
        return []
    return []


def _out(result: dict) -> str:
    return json.dumps(result, indent=2, default=str)


# ---------------------------------------------------------------------------
# Router SSH helpers (guarded)
# ---------------------------------------------------------------------------

READ_ONLY_PREFIXES = (
    "netbird status",
    "netbird peers",
    "ip addr",
    "ip route",
    "ip link",
    "ip -4 addr",
    "ip -6 addr",
    "ip -br addr",
    "uci show",
    "uci -q show",
    "cat /proc/sys/net/ipv4/ip_forward",
    "cat /etc/os-release",
    "cat /etc/config/netbird",
    "ping -c",
    "wget -q -O /dev/null",
    "logread",
    "ps ",
    "ls ",
    "uname ",
    "df -h",
    "free ",
    "uptime",
    "hostname",
    "netstat",
    "ss ",
    "dmesg",
    "mktemp",
    "tail /var/log/netbird",
    "wc -l /var/log/netbird",
    "netbird --version",
)

WRITE_MARKERS = (
    "uci set", "uci commit", "uci delete", "uci add", "uci rename",
    "/etc/init.d/", "netbird service", "netbird up", "netbird down",
    "service ", "systemctl", "rm ", "rm -r", "rm -f", "reboot", "shutdown",
    "poweroff", "halt", "chmod", "chown", "mkfs", "dd ", "iptables", "nft ",
    "echo 1 > /proc/sys", "kill ", "> /",
)


def _ssh_base(env: dict) -> list[str]:
    base = ["ssh", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-p", str(ROUTER_SSH_PORT)]
    if ROUTER_PASSWORD:
        env["SSHPASS"] = ROUTER_PASSWORD
        return ["sshpass", "-e"] + base
    return base


def _router_run(command: str) -> dict:
    if not ROUTER_HOST:
        return {"ok": False, "error": "ROUTER_HOST is not set"}
    env = dict(os.environ)
    cmd = _ssh_base(env) + [f"{ROUTER_USER}@{ROUTER_HOST}", command]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45,
                              env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "SSH timed out"}
    out = proc.stdout or ""
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        return {"ok": False, "error": f"ssh exit {proc.returncode}: {err}"}
    return {"ok": True, "output": out.rstrip("\n")}


def _allowlist(command: str) -> str | None:
    """Return None if allowed (read-only), or an error string if blocked.

    A command must match a read-only prefix, contain no shell metacharacters,
    and contain no write marker.
    """
    cmd = command.lstrip()
    if not cmd:
        return "empty command"
    for marker in (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "&"):
        if marker in cmd:
            return f"command contains disallowed shell metacharacter: {marker!r}"
    for marker in WRITE_MARKERS:
        if marker in cmd:
            return f"command is a write operation ({marker!r}) and so is blocked"
    if not cmd.startswith(READ_ONLY_PREFIXES):
        return "command is not on the read-only allowlist"
    return None


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

server = MCPServer(
    name="netbird-gl-inet",
    title="NetBird + GL.iNet router",
    version="0.1.0",
    instructions="Manage a self-hosted NetBird mesh and inspect a GL.iNet travel "
                 "router over SSH. NetBird tools read and update groups/policies. "
                 "Router commands are read-only unless ROUTER_ALLOW_WRITE=1.",
)


# --- NetBird: peers ---------------------------------------------------------

@server.tool(name="netbird_list_peers", description="List all NetBird peers.")
def netbird_list_peers() -> str:
    try:
        peers = _api_list("/peers")
        return _out({"peers": peers})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


@server.tool(name="netbird_get_peer",
             description="Get a single NetBird peer by id.")
def netbird_get_peer(peer_id: str) -> str:
    r = _api(f"/peers/{urllib.parse.quote(peer_id)}")
    return _out(r)


# --- NetBird: groups --------------------------------------------------------

@server.tool(name="netbird_list_groups", description="List all NetBird groups.")
def netbird_list_groups() -> str:
    try:
        groups = _api_list("/groups")
        return _out({"groups": groups})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


@server.tool(name="netbird_get_group",
             description="Get a single NetBird group by id.")
def netbird_get_group(group_id: str) -> str:
    r = _api(f"/groups/{urllib.parse.quote(group_id)}")
    return _out(r)


def _group_for_update(group_id: str) -> tuple[dict | None, str]:
    """Fetch current group; return (body base, error)."""
    r = _api(f"/groups/{urllib.parse.quote(group_id)}")
    if not r["ok"]:
        return None, r["error"]
    data = r["data"]
    if not isinstance(data, dict):
        return None, f"unexpected group payload: {type(data).__name__}"
    return {"name": data.get("name", ""), "peers": data.get("peers", []) or []}, ""


@server.tool(name="netbird_add_peer_to_group",
             description="Add a peer to a group. PUTs the group back with "
                         "name + peers as ID string arrays (both required, or "
                         "the API returns 422).")
def netbird_add_peer_to_group(peer_id: str, group_id: str) -> str:
    body, err = _group_for_update(group_id)
    if body is None:
        return _out({"error": err})
    if peer_id not in body["peers"]:
        body["peers"].append(peer_id)
    r = _api(f"/groups/{urllib.parse.quote(group_id)}", method="PUT", body=body)
    return _out(r)


@server.tool(name="netbird_remove_peer_from_group",
             description="Remove a peer from a group. PUTs the group back with "
                         "name + peers as ID string arrays.")
def netbird_remove_peer_from_group(peer_id: str, group_id: str) -> str:
    body, err = _group_for_update(group_id)
    if body is None:
        return _out({"error": err})
    body["peers"] = [p for p in body["peers"] if p != peer_id]
    r = _api(f"/groups/{urllib.parse.quote(group_id)}", method="PUT", body=body)
    return _out(r)


# --- NetBird: policies ------------------------------------------------------

@server.tool(name="netbird_list_policies",
             description="List all NetBird policies.")
def netbird_list_policies() -> str:
    try:
        policies = _api_list("/policies")
        return _out({"policies": policies})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


@server.tool(name="netbird_get_policy",
             description="Get a single NetBird policy by id.")
def netbird_get_policy(policy_id: str) -> str:
    r = _api(f"/policies/{urllib.parse.quote(policy_id)}")
    return _out(r)


@server.tool(name="netbird_update_policy_rules",
             description="Update a policy's rules. sources/destinations must be "
                         "arrays of group/peer ID STRINGS ([\"id1\",\"id2\"]), not "
                         "objects {\"id\":\"...\"} — objects cause a 400 JSON parse "
                         "error. Each rule dict may carry enabled/action/bidirectional.")
def netbird_update_policy_rules(policy_id: str, rules: list[dict]) -> str:
    body = {"rules": rules}
    r = _api(f"/policies/{urllib.parse.quote(policy_id)}", method="PUT", body=body)
    return _out(r)


# --- NetBird: networks / resources (best-effort) --------------------------------

@server.tool(name="netbird_list_networks",
             description="List NetBird networks and network resources. Best-effort: "
                         "endpoints may differ between NetBird.cloud vs self-hosted.")
def netbird_list_networks() -> str:
    result: dict[str, object] = {"networks": [], "resources": []}
    for path, key in (("/networks", "networks"), ("/resources", "resources")):
        try:
            result[key] = _api_list(path)
        except RuntimeError as exc:
            result[key] = {"error": str(exc)}
    return _out(result)


# --- Router --------------------------------------------------------------------

@server.tool(name="router_exec",
             description="Run a READ-ONLY command on the router over SSH "
                         "(netbird status, ip addr/route, uci show, ip_forward, "
                         "health checks). Writes are blocked. For router changes "
                         "use scripts/ in this repo.")
def router_exec(command: str) -> str:
    blocked = _allowlist(command)
    if blocked:
        return _out({"ok": False, "error": f"blocked: {blocked}"})
    return _out(_router_run(command))


@server.tool(name="router_exec_write",
             description="Run a command on the router WITH write permission (uci "
                         "set/commit, service restart, etc). Only available when "
                         "ROUTER_ALLOW_WRITE=1. Prefer scripts/ for changes.")
def router_exec_write(command: str) -> str:
    if not ROUTER_ALLOW_WRITE:
        return _out({"ok": False, "error": "ROUTER_ALLOW_WRITE is not 1 — writes "
                                           "are disabled. Use scripts/ or set "
                                           "ROUTER_ALLOW_WRITE=1 deliberately."})
    for marker in ("reboot", "shutdown", "poweroff", "halt", "mkfs",
                   "rm -f /", "> /dev/"):
        if marker in command:
            return _out({"ok": False, "error": f"blocked even with writes on: "
                                               f"contains {marker!r}"})
    return _out(_router_run(command))


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()