#!/usr/bin/env python3
"""MCP server for NetBird + guarded SSH to a GL.iNet travel router.

Exposes two families of tools:

* ``netbird_*`` — talk to the NetBird management API (peers, groups,
  policies, networks/resources).
* ``router_*``  — run **read-only** commands on the router over SSH,
  checked against per-command argv allowlists.

The server is **read-only by default**. Tools that change state
(``netbird_add_peer_to_group``, ``netbird_remove_peer_from_group``,
``netbird_update_policy_rules``) are only registered when
``NETBIRD_MCP_ALLOW_WRITE=1``. ``router_exec_write`` — a root shell on the
router — additionally needs ``ROUTER_ALLOW_WRITE=1``.

SSH to the router uses a pinned known_hosts file (``scripts/pin-router.sh``)
with ``StrictHostKeyChecking=yes``.

Configuration comes from environment variables only — never from config files
and never committed:
    NETBIRD_API_URL    default https://api.netbird.io — set to your self-hosted
                       API base, e.g. https://nb.example.com:444/api
    NETBIRD_API_TOKEN  management API token (dashboard -> API tokens)
    ROUTER_HOST        router address reachable from this machine
    ROUTER_USER        default root
    ROUTER_PASSWORD    optional; prefer an SSH key or agent. Only used if set.
    ROUTER_SSH_PORT    default 22
    ROUTER_KNOWN_HOSTS default ${XDG_CONFIG_HOME:-~/.config}/netbird-gl-inet/known_hosts
                       (pinned router host key; create with scripts/pin-router.sh)
    NETBIRD_MCP_ALLOW_WRITE default 0 — set to 1 to expose the write tools
    ROUTER_ALLOW_WRITE default 0 — with NETBIRD_MCP_ALLOW_WRITE=1, also exposes
                       router_exec_write (an unrestricted root shell)

Requires Python 3.10+. Install deps:  pip install -r requirements.txt
Run (stdio transport, used by Claude / opencode clients via config examples):
    NETBIRD_API_URL=... NETBIRD_API_TOKEN=... ROUTER_HOST=... python3 server.py
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import urllib.parse

import requests
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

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
MCP_ALLOW_WRITE = (os.environ.get("NETBIRD_MCP_ALLOW_WRITE", "0") or "0").strip() == "1"


def _default_known_hosts() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "netbird-gl-inet", "known_hosts")


ROUTER_KNOWN_HOSTS = (os.environ.get("ROUTER_KNOWN_HOSTS", "") or "").strip() or _default_known_hosts()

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

# Characters a read-only command may contain at all. Everything else — shell
# metacharacters, quotes, globs, backslashes, newlines — is rejected before
# parsing, so shlex.split() sees plain whitespace-separated words.
_SAFE_CHARS = re.compile(r"^[A-Za-z0-9 ._/:@,+=%-]+$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")       # ifname / table
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$")        # IP / hostname
_URL = re.compile(r"^https?://[A-Za-z0-9][A-Za-z0-9.:@%/,+=_-]*$")
_UCI_PATH = re.compile(r"^(network|firewall|netbird)(\.[A-Za-z0-9_@-]+){0,2}$")
_LOG_FILE = re.compile(r"^/(tmp|var/log)/netbird[A-Za-z0-9._-]*\.log$")
_LS_PATH = re.compile(r"^/[A-Za-z0-9._/-]*$")
_SMALL_INT = re.compile(r"^[0-9]{1,3}$")

# Files `cat` may read: exact paths, plus NetBird logs matching _LOG_FILE.
CAT_FILES = frozenset({
    "/proc/sys/net/ipv4/ip_forward",
    "/etc/os-release",
    "/etc/config/network",
    "/etc/config/firewall",
    "/etc/config/netbird",
})

_IP_OBJECTS = frozenset({"addr", "address", "a", "route", "r", "link", "l",
                         "neigh", "n", "rule"})
_IP_OPTS = frozenset({"-4", "-6", "-br", "-brief", "-s", "-d", "-c"})
_IP_WRITE_VERBS = frozenset({"add", "del", "delete", "set", "change", "replace",
                             "flush", "append", "prepend", "save", "restore",
                             "monitor", "test", "exec", "netns"})
_NETBIRD_STATUS_OPTS = frozenset({"-d", "--detail", "--json", "--yaml", "--ipv4"})


def _ip_ok(args: list[str]) -> bool:
    i = 0
    while i < len(args) and args[i] in _IP_OPTS:
        i += 1
    if i >= len(args) or args[i] not in _IP_OBJECTS:
        return False
    obj, rest = args[i], args[i + 1:]
    # The word after the object is the verb. iproute2 and busybox both accept
    # abbreviations (`ip link s` = set, `ip route d` = delete, `ip addr a` =
    # add), so anything other than an exact read verb is refused.
    if rest and rest[0] in ("show", "list", "ls", "lst"):
        rest = rest[1:]
    elif rest and rest[0] == "get" and obj in ("route", "r"):
        return len(rest) == 2 and bool(_HOST.match(rest[1]))
    elif rest:
        return False
    j = 0
    while j < len(rest):
        tok = rest[j]
        if tok in ("dev", "table") and j + 1 < len(rest) and _NAME.match(rest[j + 1]) \
                and rest[j + 1] not in _IP_WRITE_VERBS:
            j += 2
            continue
        if _NAME.match(tok) and tok not in _IP_WRITE_VERBS and tok not in ("dev", "table"):
            j += 1
            continue
        return False
    return True


def _flags_ok(args: list[str], allowed: str) -> bool:
    """Every arg is a single-dash flag cluster made only of `allowed` letters."""
    return all(re.fullmatch(rf"-[{re.escape(allowed)}]+", a) for a in args)


def _logread_ok(args: list[str]) -> bool:
    i = 0
    while i < len(args):
        if args[i] == "-l" and i + 1 < len(args) and _SMALL_INT.match(args[i + 1]):
            i += 2
        elif args[i] == "-e" and i + 1 < len(args) and re.fullmatch(r"[A-Za-z0-9._:@-]{1,64}", args[i + 1]):
            i += 2
        else:
            return False
    return True


def _ping_ok(args: list[str]) -> bool:
    # ping -c N [-W N] [-4|-6] HOST
    if len(args) < 3 or args[0] != "-c" or not _SMALL_INT.match(args[1]) or not 1 <= int(args[1]) <= 10:
        return False
    rest = args[2:]
    if len(rest) >= 2 and rest[0] == "-W" and _SMALL_INT.match(rest[1]):
        rest = rest[2:]
    if rest and rest[0] in ("-4", "-6"):
        rest = rest[1:]
    return len(rest) == 1 and bool(_HOST.match(rest[0]))


def _wget_ok(args: list[str]) -> bool:
    # Reachability check only: wget -q --spider [-T N] URL  (never -O / output files)
    if args[:2] != ["-q", "--spider"]:
        return False
    rest = args[2:]
    if len(rest) >= 2 and rest[0] == "-T" and _SMALL_INT.match(rest[1]):
        rest = rest[2:]
    return len(rest) == 1 and bool(_URL.match(rest[0]))


def _ls_ok(args: list[str]) -> bool:
    # ls [-lahd1] [/path]  — names only, no globs (metacharacters are rejected earlier)
    flags = [a for a in args if a.startswith("-")]
    paths = [a for a in args if not a.startswith("-")]
    if len(flags) > 1 or len(paths) > 1 or (flags and args[0] != flags[0]):
        return False
    if flags and not re.fullmatch(r"-[lahd1]+", flags[0]):
        return False
    return all(_LS_PATH.match(p) and ".." not in p.split("/") for p in paths)


def _tail_ok(args: list[str]) -> bool:
    if len(args) == 3 and args[0] == "-n" and _SMALL_INT.match(args[1]):
        args = args[2:]
    return len(args) == 1 and bool(_LOG_FILE.match(args[0]))


# Per-command argv validators. argv[0] selects the validator, which sees argv[1:].
_RULES = {
    "netbird": lambda a: a in (["--version"], ["version"])
               or (a[:1] == ["status"] and all(x in _NETBIRD_STATUS_OPTS for x in a[1:])),
    "ip": _ip_ok,
    "uci": lambda a: (a[:1] == ["-q"] and len(a) == 3 and a[1] == "show" and bool(_UCI_PATH.match(a[2])))
                     or (len(a) == 2 and a[0] == "show" and bool(_UCI_PATH.match(a[1]))),
    "cat": lambda a: len(a) == 1 and (a[0] in CAT_FILES or bool(_LOG_FILE.match(a[0]))),
    "ping": _ping_ok,
    "wget": _wget_ok,
    "logread": _logread_ok,
    "ps": lambda a: a in ([], ["w"], ["ww"], ["-w"]),
    "ls": _ls_ok,
    "uname": lambda a: _flags_ok(a, "asnrvm") and len(a) <= 1,
    "df": lambda a: a in ([], ["-h"]),
    "free": lambda a: a in ([], ["-m"], ["-k"], ["-h"]),
    "uptime": lambda a: a == [],
    "hostname": lambda a: a == [],          # `hostname NAME` would set it
    "netstat": lambda a: len(a) <= 1 and _flags_ok(a, "tulnpawW"),
    "ss": lambda a: len(a) <= 1 and _flags_ok(a, "tulnpa46"),   # never -K (kills sockets)
    "dmesg": lambda a: a == [],             # -c clears the ring buffer
    "tail": _tail_ok,
    "wc": lambda a: len(a) == 2 and a[0] == "-l" and bool(_LOG_FILE.match(a[1])),
}


def _parse_read_only(command: str) -> tuple[list[str] | None, str | None]:
    """Return (argv, None) if `command` is an allowed read-only command,
    else (None, reason)."""
    cmd = (command or "").strip(" ")
    if not cmd:
        return None, "empty command"
    if not _SAFE_CHARS.fullmatch(cmd):
        bad = sorted({c for c in cmd if not _SAFE_CHARS.fullmatch(c)})
        return None, f"command contains disallowed characters (shell metacharacters?): {bad!r}"
    try:
        argv = shlex.split(cmd, posix=True)
    except ValueError as exc:
        return None, f"cannot parse command: {exc}"
    if not argv:
        return None, "empty command"
    rule = _RULES.get(argv[0])
    if rule is None:
        return None, f"{argv[0]!r} is not on the read-only allowlist"
    try:
        ok = bool(rule(argv[1:]))
    except (ValueError, IndexError):
        ok = False
    if not ok:
        return None, f"arguments not allowed for {argv[0]!r} (see README: read-only allowlist)"
    return argv, None


def _allowlist(command: str) -> str | None:
    """Return None if allowed (read-only), or an error string if blocked."""
    return _parse_read_only(command)[1]


# Lines that may carry secrets in `uci show` / `cat /etc/config/*` output
# (PPPoE passwords, WireGuard private/preshared keys, Wi-Fi keys ...).
_SECRET_KEYS = r"(?:private_key|preshared_key|key|password|passwd|psk|secret|token|auth_key)"
_REDACT_UCI = re.compile(rf"^([^=\n]*\.{_SECRET_KEYS}=).*$", re.MULTILINE | re.IGNORECASE)
_REDACT_CFG = re.compile(rf"^(\s*(?:option|list)\s+{_SECRET_KEYS}\s+).*$", re.MULTILINE | re.IGNORECASE)


def _redact(text: str) -> str:
    text = _REDACT_UCI.sub(r"\1'<redacted>'", text)
    return _REDACT_CFG.sub(r"\1'<redacted>'", text)


def _ssh_base(env: dict) -> list[str]:
    """ssh argv prefix: pinned host key, never trust-on-first-use."""
    base = ["ssh", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={ROUTER_KNOWN_HOSTS}",
            "-p", str(ROUTER_SSH_PORT)]
    if ROUTER_PASSWORD:
        env["SSHPASS"] = ROUTER_PASSWORD
        return ["sshpass", "-e"] + base
    return base


def _router_run(command: str) -> dict:
    if not ROUTER_HOST:
        return {"ok": False, "error": "ROUTER_HOST is not set"}
    if not (os.path.isfile(ROUTER_KNOWN_HOSTS) and os.path.getsize(ROUTER_KNOWN_HOSTS) > 0):
        return {"ok": False, "error": f"no pinned router host key at {ROUTER_KNOWN_HOSTS}. "
                                      "Run scripts/pin-router.sh (or set ROUTER_KNOWN_HOSTS)."}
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


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

# --- NetBird: peers ---------------------------------------------------------

def netbird_list_peers() -> str:
    try:
        peers = _api_list("/peers")
        return _out({"peers": peers})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


def netbird_get_peer(peer_id: str) -> str:
    r = _api(f"/peers/{urllib.parse.quote(peer_id, safe='')}")
    return _out(r)


# --- NetBird: groups --------------------------------------------------------

def netbird_list_groups() -> str:
    try:
        groups = _api_list("/groups")
        return _out({"groups": groups})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


def netbird_get_group(group_id: str) -> str:
    r = _api(f"/groups/{urllib.parse.quote(group_id, safe='')}")
    return _out(r)


def _group_for_update(group_id: str) -> tuple[dict | None, str]:
    """Fetch current group; return (body base, error)."""
    r = _api(f"/groups/{urllib.parse.quote(group_id, safe='')}")
    if not r["ok"]:
        return None, r["error"]
    data = r["data"]
    if not isinstance(data, dict):
        return None, f"unexpected group payload: {type(data).__name__}"
    peers = []
    for p in data.get("peers", []) or []:
        peers.append(p.get("id") if isinstance(p, dict) else p)
    return {"name": data.get("name", ""), "peers": [p for p in peers if p]}, ""


def netbird_add_peer_to_group(peer_id: str, group_id: str) -> str:
    body, err = _group_for_update(group_id)
    if body is None:
        return _out({"error": err})
    if peer_id not in body["peers"]:
        body["peers"].append(peer_id)
    r = _api(f"/groups/{urllib.parse.quote(group_id, safe='')}", method="PUT", body=body)
    return _out(r)


def netbird_remove_peer_from_group(peer_id: str, group_id: str) -> str:
    body, err = _group_for_update(group_id)
    if body is None:
        return _out({"error": err})
    body["peers"] = [p for p in body["peers"] if p != peer_id]
    r = _api(f"/groups/{urllib.parse.quote(group_id, safe='')}", method="PUT", body=body)
    return _out(r)


# --- NetBird: policies ------------------------------------------------------

def netbird_list_policies() -> str:
    try:
        policies = _api_list("/policies")
        return _out({"policies": policies})
    except RuntimeError as exc:
        return _out({"error": str(exc)})


def netbird_get_policy(policy_id: str) -> str:
    r = _api(f"/policies/{urllib.parse.quote(policy_id, safe='')}")
    return _out(r)


def netbird_update_policy_rules(policy_id: str, rules: list[dict]) -> str:
    body = {"rules": rules}
    r = _api(f"/policies/{urllib.parse.quote(policy_id, safe='')}", method="PUT", body=body)
    return _out(r)


# --- NetBird: networks / resources (best-effort) ----------------------------

def netbird_list_networks() -> str:
    result: dict[str, object] = {"networks": [], "resources": []}
    for path, key in (("/networks", "networks"), ("/resources", "resources")):
        try:
            result[key] = _api_list(path)
        except RuntimeError as exc:
            result[key] = {"error": str(exc)}
    return _out(result)


# --- Router ------------------------------------------------------------------

def router_exec(command: str) -> str:
    argv, blocked = _parse_read_only(command)
    if blocked:
        return _out({"ok": False, "error": f"blocked: {blocked}"})
    # Re-quote every word so the router's shell sees exactly the validated argv.
    res = _router_run(" ".join(shlex.quote(a) for a in argv))
    if res.get("ok") and argv[0] in ("uci", "cat"):
        res["output"] = _redact(res["output"])
    return _out(res)


def router_exec_write(command: str) -> str:
    # Only registered when NETBIRD_MCP_ALLOW_WRITE=1 and ROUTER_ALLOW_WRITE=1.
    # This is a ROOT SHELL. The marker check below only catches obvious
    # accidents; it is trivially bypassed (e.g. /sbin/rebo''ot) and is NOT a
    # security control.
    if not (MCP_ALLOW_WRITE and ROUTER_ALLOW_WRITE):
        return _out({"ok": False, "error": "router writes are disabled. Set "
                                           "NETBIRD_MCP_ALLOW_WRITE=1 and "
                                           "ROUTER_ALLOW_WRITE=1 deliberately, or "
                                           "use scripts/."})
    for marker in ("reboot", "shutdown", "poweroff", "halt", "mkfs",
                   "rm -f /", "> /dev/"):
        if marker in command:
            return _out({"ok": False, "error": f"blocked (accident guard, not a "
                                               f"security control): contains {marker!r}"})
    return _out(_router_run(command))


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)

READ_TOOLS = [
    (netbird_list_peers, "List all NetBird peers."),
    (netbird_get_peer, "Get a single NetBird peer by id."),
    (netbird_list_groups, "List all NetBird groups."),
    (netbird_get_group, "Get a single NetBird group by id."),
    (netbird_list_policies, "List all NetBird policies."),
    (netbird_get_policy, "Get a single NetBird policy by id."),
    (netbird_list_networks, "List NetBird networks and network resources. Best-effort: "
                            "endpoints may differ between NetBird.cloud vs self-hosted."),
    (router_exec, "Run a READ-ONLY command on the router over SSH. Only an argv "
                  "allowlist is accepted: netbird status/--version; ip "
                  "addr|route|link|neigh|rule show; uci [-q] show "
                  "network|firewall|netbird; cat of ip_forward, os-release, "
                  "/etc/config/{network,firewall,netbird} or NetBird logs; ping -c N; "
                  "wget -q --spider URL; logread [-e PAT] [-l N]; ps; ls; uname; df; "
                  "free; uptime; hostname; netstat/ss flags; dmesg; tail/wc -l of "
                  "NetBird logs. No shell metacharacters. Secrets in config output "
                  "are redacted. For router changes use scripts/ in this repo."),
]

NETBIRD_WRITE_TOOLS = [
    (netbird_add_peer_to_group, "WRITE: add a peer to a group (changes who can reach "
                                "what on the mesh). PUTs the group back with name + "
                                "peers as ID string arrays (both required, or the API "
                                "returns 422)."),
    (netbird_remove_peer_from_group, "WRITE: remove a peer from a group. PUTs the group "
                                     "back with name + peers as ID string arrays."),
    (netbird_update_policy_rules, "WRITE: replace a policy's rules (changes mesh access). "
                                  "sources/destinations must be arrays of group/peer ID "
                                  "STRINGS ([\"id1\",\"id2\"]), not objects "
                                  "{\"id\":\"...\"} — objects cause a 400 JSON parse "
                                  "error. Each rule dict may carry "
                                  "enabled/action/bidirectional."),
]

ROUTER_WRITE_TOOL = (
    router_exec_write,
    "DANGEROUS: unrestricted ROOT SHELL on the router. Use only interactively, "
    "with a human reviewing each command. The small denylist (reboot, mkfs, ...) "
    "is an accident guard, not a security control. Prefer scripts/ for changes.",
)


def build_server(allow_write: bool = MCP_ALLOW_WRITE,
                 router_write: bool = ROUTER_ALLOW_WRITE) -> MCPServer:
    """Build the MCP server. Write tools are registered only when
    allow_write is True (NETBIRD_MCP_ALLOW_WRITE=1); router_exec_write
    additionally needs router_write (ROUTER_ALLOW_WRITE=1)."""
    mode = "read-only" if not allow_write else "WRITE-ENABLED"
    srv = MCPServer(
        name="netbird-gl-inet",
        title="NetBird + GL.iNet router",
        version="0.2.0",
        instructions="Inspect a self-hosted NetBird mesh and a GL.iNet travel router "
                     f"over SSH. This server is {mode}. Write tools are only exposed "
                     "when NETBIRD_MCP_ALLOW_WRITE=1; router_exec_write (a root "
                     "shell) also needs ROUTER_ALLOW_WRITE=1.",
    )
    for fn, desc in READ_TOOLS:
        srv.tool(name=fn.__name__, description=desc, annotations=READ_ONLY)(fn)
    if allow_write:
        for fn, desc in NETBIRD_WRITE_TOOLS:
            srv.tool(name=fn.__name__, description=desc, annotations=WRITE)(fn)
        if router_write:
            fn, desc = ROUTER_WRITE_TOOL
            srv.tool(name=fn.__name__, description=desc, annotations=WRITE)(fn)
    return srv


server = build_server()


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()