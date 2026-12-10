"""Security regression tests: write-tool gating (D), read-only router argv
allowlist (E) and pinned SSH host keys (A). No network: subprocess.run is
replaced by a fake that records argv."""

import asyncio
import subprocess

import pytest

import server as S
from test_server import NETBIRD_WRITE_TOOLS, READ_TOOLS, WRITE_TOOLS


def _tools(srv):
    return {t.name: t for t in asyncio.run(srv.list_tools())}


# --- D: read-only by default ----------------------------------------------------

def test_write_tools_hidden_by_default():
    names = set(_tools(S.build_server(allow_write=False, router_write=False)))
    assert names == READ_TOOLS
    assert not names & WRITE_TOOLS


def test_router_write_flag_alone_does_not_expose_anything():
    names = set(_tools(S.build_server(allow_write=False, router_write=True)))
    assert not names & WRITE_TOOLS


def test_write_tools_shown_with_env_flag():
    tools = _tools(S.build_server(allow_write=True, router_write=False))
    assert set(tools) == READ_TOOLS | NETBIRD_WRITE_TOOLS
    tools = _tools(S.build_server(allow_write=True, router_write=True))
    assert set(tools) == READ_TOOLS | WRITE_TOOLS


def test_annotations():
    tools = _tools(S.build_server(allow_write=True, router_write=True))
    for name in READ_TOOLS:
        assert tools[name].annotations.read_only_hint is True, name
        assert tools[name].annotations.destructive_hint is False, name
    for name in WRITE_TOOLS:
        assert tools[name].annotations.read_only_hint is False, name
        assert tools[name].annotations.destructive_hint is True, name


def test_router_exec_write_refuses_when_flags_off(monkeypatch):
    monkeypatch.setattr(S, "MCP_ALLOW_WRITE", False)
    monkeypatch.setattr(S, "ROUTER_ALLOW_WRITE", True)
    called = []
    monkeypatch.setattr(S, "_router_run", lambda c: called.append(c) or {"ok": True})
    assert "disabled" in S.router_exec_write("uci set network.x=y")
    assert not called


# --- E: argv allowlist ---------------------------------------------------------------

BYPASSES = [
    "cat /etc/config/netbird /etc/shadow",
    "cat /etc/shadow",
    "cat /etc/config/wireless",
    "cat /etc/config/../shadow",
    "uci show",
    "uci show wireless",
    "uci -q show wireless",
    "uci show wireless.default_radio0.key",
    "uci set network.x=y",
    "uci -c /etc show network",
    "dmesg -c",
    "dmesg -C",
    "mktemp",
    "mktemp /tmp/x",
    "wget -q -O /dev/null http://x -O /etc/rc.local",
    "wget -q -O /dev/null http://x",
    "wget -q --spider http://x -O /etc/rc.local",
    "wget -q --spider http://x http://y",
    "cat /etc/config/netbird; id",
    "cat /etc/config/netbird && id",
    "cat /etc/config/netbird | sh",
    "cat $(id)",
    "cat `id`",
    "cat /etc/config/netbird > /tmp/x",
    "cat /etc/config/netbird\nid",
    "cat /etc/os-release\n",
    "cat /etc/os-release\tid",
    "cat '/etc/shadow'",
    "cat /etc/conf*/netbird",
    "hostname evil",
    "ip addr add 1.2.3.4/32 dev br-lan",
    "ip route del default",
    "ip link set wt0 down",
    "ip -batch /tmp/x",
    "ip addr flush dev wt0",
    # iproute2/busybox accept abbreviated verbs: these are set/add/delete/flush.
    "ip link s dev wt0 down",
    "ip addr a 10.0.0.1 dev br-lan",
    "ip route d default",
    "ip neigh f dev br-lan",
    "ip rule a table 5",
    "ip route ap default dev wt0",
    "ip link dev wt0",
    "ss -K",
    "ss -tK",
    "netstat -tulnp extra",
    "logread -f",
    "logread -e x -f",
    "ping -c 1 -f 10.0.0.1",
    "ping 10.0.0.1",
    "ping -c 1000 10.0.0.1",
    "ping -c 1 -I br-lan 10.0.0.1",
    "netbird up --setup-key x",
    "netbird down",
    "netbird service stop",
    "netbird status --daemon-addr unix:///tmp/x",
    "netbird peers",
    "tail /etc/shadow",
    "tail -f /tmp/netbird.log",
    "wc -l /etc/shadow",
    "ls -la /root /etc",
    "ls /etc/../root",
    "uname -a -r",
    "reboot",
    "rm -f /etc/config/firewall",
    "sh -c id",
    "busybox cat /etc/shadow",
    "/bin/cat /etc/shadow",
    "",
    "   ",
    "ci show",
]

ALLOWED = [
    "netbird status",
    "netbird status -d",
    "netbird status --json",
    "netbird --version",
    "netbird version",
    "ip addr",
    "ip addr show wt0",
    "ip addr show dev wt0",
    "ip -4 addr show wt0",
    "ip -6 addr",
    "ip -br addr",
    "ip route",
    "ip route show table all",
    "ip route get 100.64.0.1",
    "ip link",
    "ip link show wt0",
    "uci show network",
    "uci show firewall",
    "uci show netbird",
    "uci -q show network.netbird",
    "uci show firewall.netbird.input",
    "cat /proc/sys/net/ipv4/ip_forward",
    "cat /etc/os-release",
    "cat /etc/config/netbird",
    "cat /etc/config/network",
    "cat /etc/config/firewall",
    "cat /tmp/netbird.log",
    "cat /var/log/netbird-client.log",
    "ping -c 1 10.0.0.1",
    "ping -c 3 -W 2 100.64.0.1",
    "wget -q --spider http://100.64.0.1:8080/",
    "wget -q --spider -T 5 https://nb.example.com/health",
    "logread",
    "logread -e netbird",
    "logread -l 50",
    "logread -e netbird -l 100",
    "ps",
    "ps w",
    "ls /etc/netbird",
    "ls -la /etc/netbird",
    "ls",
    "uname -a",
    "uname",
    "df -h",
    "free",
    "free -m",
    "uptime",
    "hostname",
    "netstat -tulnp",
    "ss -tulnp",
    "dmesg",
    "tail /tmp/netbird.log",
    "tail -n 50 /var/log/netbird.log",
    "wc -l /var/log/netbird.log",
]


@pytest.mark.parametrize("cmd", BYPASSES)
def test_bypass_blocked(cmd):
    assert S._allowlist(cmd) is not None, f"should be blocked: {cmd!r}"


@pytest.mark.parametrize("cmd", ALLOWED)
def test_legit_allowed(cmd):
    assert S._allowlist(cmd) is None, f"should be allowed: {cmd!r} -> {S._allowlist(cmd)}"


@pytest.fixture
def fake_ssh(monkeypatch, tmp_path):
    kh = tmp_path / "known_hosts"
    kh.write_text("router.test ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFakeFakeFakeFakeFakeFakeFakeFake\n")
    monkeypatch.setattr(S, "ROUTER_HOST", "router.test")
    monkeypatch.setattr(S, "ROUTER_KNOWN_HOSTS", str(kh))
    monkeypatch.setattr(S, "ROUTER_PASSWORD", "")
    state = {"calls": [], "kh": str(kh), "stdout": "ok\n"}

    def run(cmd, **kw):
        state["calls"].append({"argv": cmd, "env": kw.get("env", {})})
        return subprocess.CompletedProcess(cmd, 0, stdout=state["stdout"], stderr="")

    monkeypatch.setattr(S.subprocess, "run", run)
    return state


def test_blocked_command_never_reaches_ssh(fake_ssh):
    out = S.router_exec("cat /etc/config/netbird; id")
    assert "blocked" in out
    assert fake_ssh["calls"] == []


def test_allowed_command_is_requoted(fake_ssh):
    S.router_exec("uci -q show network")
    assert fake_ssh["calls"][-1]["argv"][-1] == "uci -q show network"


def test_config_secrets_are_redacted(fake_ssh):
    fake_ssh["stdout"] = (
        "network.wan.proto='pppoe'\n"
        "network.wan.password='hunter2'\n"
        "network.wg0.private_key='c2VjcmV0'\n"
    )
    out = S.router_exec("uci show network")
    assert "hunter2" not in out and "c2VjcmV0" not in out
    assert "pppoe" in out
    fake_ssh["stdout"] = "config interface 'wan'\n\toption password 'hunter2'\n\toption proto 'pppoe'\n"
    out = S.router_exec("cat /etc/config/network")
    assert "hunter2" not in out and "pppoe" in out


# --- A: pinned host keys ---------------------------------------------------------------

@pytest.mark.parametrize("password", ["", "pw"])
def test_ssh_argv_pins_host_key(fake_ssh, monkeypatch, password):
    monkeypatch.setattr(S, "ROUTER_PASSWORD", password)
    S.router_exec("netbird status")
    argv = fake_ssh["calls"][-1]["argv"]
    joined = " ".join(argv)
    assert "StrictHostKeyChecking=yes" in argv
    assert f"UserKnownHostsFile={fake_ssh['kh']}" in argv
    assert "StrictHostKeyChecking=no" not in joined
    assert "/dev/null" not in joined
    assert "pw" not in argv  # password only via SSHPASS env
    if password:
        assert argv[:2] == ["sshpass", "-e"]
        assert fake_ssh["calls"][-1]["env"]["SSHPASS"] == "pw"


def test_missing_pin_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "ROUTER_HOST", "router.test")
    monkeypatch.setattr(S, "ROUTER_KNOWN_HOSTS", str(tmp_path / "nope"))
    called = []
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: called.append(a))
    out = S.router_exec("netbird status")
    assert "pin-router.sh" in out
    assert not called


def test_default_known_hosts_path(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert S._default_known_hosts() == str(tmp_path / "netbird-gl-inet" / "known_hosts")
