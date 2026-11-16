"""Smoke tests for the NetBird + router MCP server.

Run with:
    python3 test_server.py

Checks that:
  1. All expected tools are registered on the server.
  2. The router read-only allowlist blocks writes, metacharacters and
     unknown commands, and allows the documented read-only set.
  3. `router_exec_write` refuses when ROUTER_ALLOW_WRITE is not 1.
  4. A live MCP stdio handshake (initialize + tools/list) succeeds.
"""

import asyncio
import sys

import server as S
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED = {
    "netbird_list_peers", "netbird_get_peer",
    "netbird_list_groups", "netbird_get_group",
    "netbird_add_peer_to_group", "netbird_remove_peer_from_group",
    "netbird_list_policies", "netbird_get_policy",
    "netbird_update_policy_rules", "netbird_list_networks",
    "router_exec", "router_exec_write",
}

ALLOWLIST_CASES = [
    ("netbird status", True),
    ("ip addr show wt0", True),
    ("uci show firewall", True),
    ("cat /proc/sys/net/ipv4/ip_forward", True),
    ("ping -c 1 10.0.0.1", True),
    ("uci set network.x=y", False),
    ("reboot", False),
    ("rm -f /etc/config/firewall", False),
    ("cat /etc/config/firewall; rm /etc/config/firewall", False),
    ("netbird up --setup-key x", False),
    ("", False),
    ("ci show", False),
]


async def stdio_handshake() -> bool:
    params = StdioServerParameters(command=sys.executable, args=["server.py"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            return EXPECTED <= names


async def main() -> int:
    fails = 0

    registered = {t.name for t in await S.server.list_tools()}
    missing = EXPECTED - registered
    extra = registered - EXPECTED
    if missing:
        print(f"FAIL: missing tools {sorted(missing)}")
        fails += 1
    if extra:
        print(f"info: extra tools {sorted(extra)}")
    print(f"tools registered: {len(registered)}")

    for cmd, should_allow in ALLOWLIST_CASES:
        res = S._allowlist(cmd)
        ok = res is None if should_allow else res is not None
        status = "OK " if ok else "FAIL"
        if not ok:
            fails += 1
        print(f"  {status} {cmd!r:<50} allow={should_allow} -> {'allowed' if res is None else 'blocked'}")

    rw = S.router_exec_write("uci set network.x=y")
    if "ROUTER_ALLOW_WRITE" in rw:
        print("  OK  router_exec_write refuses when ROUTER_ALLOW_WRITE!=1")
    else:
        print("  FAIL router_exec_write did not refuse:", rw)
        fails += 1

    if await stdio_handshake():
        print("  OK  stdio handshake (initialize + tools/list)")
    else:
        print("  FAIL stdio handshake")
        fails += 1

    print("RESULT:", "PASS" if fails == 0 else f"FAIL ({fails})")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))