# Changelog

## Unreleased — security hardening ("pin-and-gate")

### Security
- **Python dependencies pinned with hashes.** `mcp/requirements.in` holds the
  top-level ranges (`mcp>=2.0,<3`, since `server.py` needs `MCPServer` from
  mcp 2.x; `requests>=2.28,<3`). `mcp/requirements.txt` (runtime) and
  `mcp/requirements-dev.txt` (+ pytest) are generated from it with
  `uv pip compile --universal --generate-hashes` for Python 3.10+, using
  nothing newer than 2026-11-26. `pip install -r requirements.txt` now
  installs exact, hash-checked versions; CI installs the dev lock with
  `--require-hashes` and runs `pip check`. `mcp/test_requirements.py` fails if
  a lock entry is unpinned or unhashed, or a top-level dependency is missing.
- **Router SSH host key is pinned.** `scripts/_common.sh` and the MCP server
  no longer use `StrictHostKeyChecking=no` / `UserKnownHostsFile=/dev/null`.
  They use `StrictHostKeyChecking=yes` with a pinned file
  (`ROUTER_KNOWN_HOSTS`, default
  `${XDG_CONFIG_HOME:-~/.config}/netbird-gl-inet/known_hosts`) and refuse to
  connect without one.
- New `scripts/pin-router.sh`: scans the router's host keys, shows SHA256
  fingerprints, and pins them only after you confirm them against the router
  console (`dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key`).
  Non-interactive use needs `--yes --fingerprint SHA256:…`, which must match.
- **Setup key kept off command lines.** `enrol.sh` sends it over ssh stdin;
  the router stores it in a mode-0600 `mktemp` file, uses
  `netbird up --setup-key-file` (fallback: `NB_SETUP_KEY` env) and deletes it.
  A failed `netbird up` now aborts instead of being hidden by `|| true`.
- `NETBIRD_MGMT_URL`, `VERIFY_URLS` and `VERIFY_IPS` are passed over stdin
  instead of being spliced into the remote shell command (no quoting bugs or
  injection).
- **NetBird tarball verified.** `install-netbird.sh` checks sha256 against the
  release's `netbird_<version>_checksums.txt`; fails closed on mismatch or a
  missing file/entry. Optional `NETBIRD_SHA256` extra pin.
- **MCP read-only by default.** `netbird_add_peer_to_group`,
  `netbird_remove_peer_from_group` and `netbird_update_policy_rules` are only
  registered with `NETBIRD_MCP_ALLOW_WRITE=1`; `router_exec_write` additionally
  needs `ROUTER_ALLOW_WRITE=1` and is documented as a root shell. Tools carry
  `readOnlyHint` / `destructiveHint` annotations.
- **Router read-only allowlist rewritten** from prefix matching to `shlex` +
  per-command argv rules. Blocks e.g. `cat /etc/config/netbird /etc/shadow`,
  `uci show wireless`, `dmesg -c`, `mktemp`, `wget … -O /etc/rc.local`,
  `hostname NAME`, `ss -K`, `ip addr add …`, and abbreviated `ip` verbs
  (`ip route d …`, `ip link s …`): only exact `show`/`list`/`ls`/`lst` and
  `ip route get ADDR` are accepted. Secrets in `uci show` / config
  `cat` output are redacted. `mktemp` and `netbird peers` were dropped;
  `wget -q -O /dev/null URL` became `wget -q --spider URL`.
- `configure-firewall.sh`: opt-in `ROUTER_ZONE_INPUT=REJECT|DROP` for the
  `netbird` zone (default stays `ACCEPT`; the script now warns about it).

### Fixed
- `netbird_add_peer_to_group` / `remove`: group peers returned by the API as
  objects are converted to ID strings before the PUT; IDs are URL-encoded
  including `/`.
- docs/setup.md no longer claims a consumed one-off setup key can be reused.

### Added
- `docs/lost-device.md` runbook.
- CI: shell tests (`tests/test_scripts.sh`, fake ssh/curl) and MCP pytest
  suite, alongside shellcheck.
