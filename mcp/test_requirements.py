"""The MCP server's lockfiles must pin every package with == and a sha256 hash."""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _entries(lock):
    entries, cur = {}, None
    for line in (HERE / lock).read_text().splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==\S+", line)
        if m:
            cur = _norm(m.group(1))
            entries.setdefault(cur, []).append(line)
        elif cur and line.startswith("    "):
            entries[cur][-1] += "\n" + line
        elif line.strip() and not line.startswith("#") and not line.startswith(" "):
            raise AssertionError(f"{lock}: unpinned line: {line!r}")
    return entries


def _top_level(infile):
    names = set()
    for line in (HERE / infile).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-r "):
            names |= _top_level(line[3:].strip())
            continue
        names.add(_norm(re.match(r"[A-Za-z0-9._-]+", line).group(0)))
    return names


def test_runtime_lock_covers_requirements_in():
    assert _top_level("requirements.in") <= set(_entries("requirements.txt"))


def test_dev_lock_covers_requirements_dev_in():
    assert _top_level("requirements-dev.in") <= set(_entries("requirements-dev.txt"))


def test_every_lock_entry_is_hashed():
    for lock in ("requirements.txt", "requirements-dev.txt"):
        for es in _entries(lock).values():
            for e in es:
                assert "--hash=sha256:" in e, f"{lock}: no hash for {e.splitlines()[0]}"


def test_mcp_is_major_2():
    mcp = _entries("requirements.txt")["mcp"][0]
    assert re.match(r"mcp==2\.", mcp), mcp
