"""Smoke tests for the NetBird + router MCP server (pytest).

Run from the repo root:  python -m pytest mcp
No network access: nothing here talks to NetBird or a router.
"""

import asyncio
import os
import sys
from pathlib import Path

import server as S
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent

READ_TOOLS = {
    "netbird_list_peers", "netbird_get_peer",
    "netbird_list_groups", "netbird_get_group",
    "netbird_list_policies", "netbird_get_policy",
    "netbird_list_networks", "router_exec",
}
NETBIRD_WRITE_TOOLS = {
    "netbird_add_peer_to_group", "netbird_remove_peer_from_group",
    "netbird_update_policy_rules",
}
WRITE_TOOLS = NETBIRD_WRITE_TOOLS | {"router_exec_write"}


def _names(srv) -> set[str]:
    return {t.name for t in asyncio.run(srv.list_tools())}


def test_module_server_is_read_only_without_env():
    # The test environment does not set NETBIRD_MCP_ALLOW_WRITE.
    assert os.environ.get("NETBIRD_MCP_ALLOW_WRITE") != "1"
    assert _names(S.server) == READ_TOOLS


def _list_tools_over_stdio(extra_env: dict) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("NETBIRD_MCP_ALLOW_WRITE", "ROUTER_ALLOW_WRITE")}
    env.update(extra_env)
    params = StdioServerParameters(command=sys.executable,
                                   args=[str(HERE / "server.py")], env=env,
                                   cwd=str(HERE))

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                return {t.name: t for t in tools.tools}

    return asyncio.run(run())


def test_stdio_handshake_default_is_read_only():
    tools = _list_tools_over_stdio({})
    assert set(tools) == READ_TOOLS
    for t in tools.values():
        assert t.annotations.read_only_hint is True


def test_stdio_handshake_with_write_env():
    tools = _list_tools_over_stdio({"NETBIRD_MCP_ALLOW_WRITE": "1"})
    assert set(tools) == READ_TOOLS | NETBIRD_WRITE_TOOLS
    for name in NETBIRD_WRITE_TOOLS:
        assert tools[name].annotations.destructive_hint is True
        assert tools[name].annotations.read_only_hint is False


def test_stdio_router_write_needs_both_flags():
    assert "router_exec_write" not in _list_tools_over_stdio({"ROUTER_ALLOW_WRITE": "1"})
    tools = _list_tools_over_stdio({"NETBIRD_MCP_ALLOW_WRITE": "1", "ROUTER_ALLOW_WRITE": "1"})
    assert set(tools) == READ_TOOLS | WRITE_TOOLS
    assert tools["router_exec_write"].annotations.destructive_hint is True
    assert "ROOT SHELL" in tools["router_exec_write"].description
