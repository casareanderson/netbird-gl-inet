#!/bin/sh
# shellcheck disable=SC2016 # single-quoted sh -c bodies expand in the child shell
# Offline tests for scripts/*.sh. Never touches a real router or NetBird:
# ssh, sshpass, ssh-keyscan and curl are replaced by fakes on PATH that record
# their argv/stdin.
#
# Run: sh tests/test_scripts.sh
set -u
exec </dev/null   # fakes read stdin; never block on a terminal

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT
FAILS=0
PASSES=0

ok()   { PASSES=$((PASSES + 1)); printf 'ok   %s\n' "$*"; }
fail() { FAILS=$((FAILS + 1)); printf 'FAIL %s\n' "$*"; }
check() { # check DESC CMD...
  desc="$1"; shift
  if "$@"; then ok "$desc"; else fail "$desc"; fi
}

# --- fakes -------------------------------------------------------------------
BIN="$W/bin"; LOG="$W/log"; mkdir -p "$BIN" "$LOG"

cat > "$BIN/ssh" <<'FAKE'
#!/bin/sh
# Fake ssh: one argv element per line in ssh.argv, stdin in ssh.stdin.
n=$(( $(cat "$LOG/ssh.count" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$LOG/ssh.count"
for a in "$@"; do printf '%s\n' "$a"; done >> "$LOG/ssh.argv"
printf '%s\n' "$@" > "$LOG/ssh.argv.$n"
cat > "$LOG/ssh.stdin.$n"
FAKE
cat > "$BIN/sshpass" <<'FAKE'
#!/bin/sh
for a in "$@"; do printf '%s\n' "$a"; done >> "$LOG/sshpass.argv"
shift   # -e
exec "$@"
FAKE
cat > "$BIN/ssh-keyscan" <<'FAKE'
#!/bin/sh
for a in "$@"; do printf '%s\n' "$a"; done >> "$LOG/ssh-keyscan.argv"
cat "$FAKE_KEYSCAN"
FAKE
cat > "$BIN/curl" <<'FAKE'
#!/bin/sh
# Fake curl: serves files from $FAKE_RELEASE by basename of the URL.
out=''; url=''
while [ $# -gt 0 ]; do
  case $1 in -o) out="$2"; shift ;; -A) shift ;; -*) ;; *) url="$1" ;; esac
  shift
done
f="$FAKE_RELEASE/${url##*/}"
[ -f "$f" ] || exit 22
cp "$f" "$out"
FAKE
chmod +x "$BIN"/*
export LOG
PATH="$BIN:$PATH"; export PATH

reset_log() { rm -rf "$LOG"; mkdir -p "$LOG"; }

# --- pinned known_hosts for a fake router -------------------------------------
ssh-keygen -q -t ed25519 -N '' -f "$W/hostkey" >/dev/null
ssh-keygen -q -t ed25519 -N '' -f "$W/otherkey" >/dev/null
HOST=router.test
printf '%s %s\n' "$HOST" "$(cat "$W/hostkey.pub")" | awk '{print $1, $2, $3}' > "$W/scan.txt"
FP="$(ssh-keygen -l -E sha256 -f "$W/hostkey.pub" | awk '{print $2}')"
OTHER_FP="$(ssh-keygen -l -E sha256 -f "$W/otherkey.pub" | awk '{print $2}')"
export FAKE_KEYSCAN="$W/scan.txt"

export ROUTER_HOST="$HOST" ROUTER_USER=root
unset ROUTER_PASSWORD SSHPASS ROUTER_SSH_PORT XDG_CONFIG_HOME 2>/dev/null || true
KH="$W/cfg/known_hosts"
export ROUTER_KNOWN_HOSTS="$KH"

# --- pin-router.sh --------------------------------------------------------------
reset_log
check "pin: non-interactive without --yes is refused" \
  sh -c '! "$1/scripts/pin-router.sh" </dev/null >/dev/null 2>&1' _ "$ROOT"
check "pin: --yes without --fingerprint is refused" \
  sh -c '! "$1/scripts/pin-router.sh" --yes </dev/null >/dev/null 2>&1' _ "$ROOT"
check "pin: --yes with a non-matching fingerprint is refused" \
  sh -c '! "$1/scripts/pin-router.sh" --yes --fingerprint "$2" </dev/null >/dev/null 2>&1' _ "$ROOT" "$OTHER_FP"
check "pin: nothing written after refusals" test ! -e "$KH"
check "pin: --yes with the matching fingerprint succeeds" \
  sh -c '"$1/scripts/pin-router.sh" --yes --fingerprint "$2" </dev/null >/dev/null 2>&1' _ "$ROOT" "$FP"
check "pin: known_hosts has the router key" sh -c 'ssh-keygen -F "$1" -f "$2" >/dev/null' _ "$HOST" "$KH"
check "pin: known_hosts is mode 600" sh -c '[ "$(ls -l "$1" | cut -c1-10)" = "-rw-------" ]' _ "$KH"

check "pin: non-default port is pinned as [host]:port" \
  sh -c 'ROUTER_SSH_PORT=2222 ROUTER_KNOWN_HOSTS="$3" "$1/scripts/pin-router.sh" --yes --fingerprint "$2" </dev/null >/dev/null 2>&1 && ssh-keygen -F "[router.test]:2222" -f "$3" >/dev/null' _ "$ROOT" "$FP" "$W/kh2222"

# --- enrol.sh: setup key never in argv ---------------------------------------------
KEY="SETUPKEY-1234-abcd' ; touch $W/pwned ; echo '"
URL='https://nb.example.test:444'

run_enrol() {
  NETBIRD_SETUP_KEY="$KEY" NETBIRD_MGMT_URL="$URL" "$ROOT/scripts/enrol.sh" >"$LOG/out" 2>&1
}

reset_log
mv "$KH" "$KH.saved"
if NETBIRD_SETUP_KEY="$KEY" NETBIRD_MGMT_URL="$URL" "$ROOT/scripts/enrol.sh" >"$LOG/out" 2>&1; then
  fail "enrol: should fail without pin"
else
  check "enrol: no-pin error tells the user to run pin-router.sh" grep -q 'pin-router.sh' "$LOG/out"
  check "enrol: ssh not called without pin" test ! -e "$LOG/ssh.argv"
fi
mv "$KH.saved" "$KH"

for mode in key password; do
  reset_log
  if [ "$mode" = password ]; then export ROUTER_PASSWORD='hunter2'; else unset ROUTER_PASSWORD; fi
  if run_enrol; then ok "enrol ($mode): runs against fake ssh"; else fail "enrol ($mode): runs against fake ssh"; cat "$LOG/out"; fi
  check "enrol ($mode): setup key not in ssh argv" sh -c '! grep -qF "SETUPKEY-1234" "$1"' _ "$LOG/ssh.argv"
  if [ "$mode" = password ]; then
    check "enrol ($mode): setup key not in sshpass argv" sh -c '! grep -qF "SETUPKEY-1234" "$1"' _ "$LOG/sshpass.argv"
    check "enrol ($mode): password not in sshpass argv" sh -c '! grep -qF "hunter2" "$1"' _ "$LOG/sshpass.argv"
  fi
  check "enrol ($mode): mgmt URL not in ssh argv" sh -c '! grep -qF "nb.example.test" "$1"' _ "$LOG/ssh.argv"
  check "enrol ($mode): setup key sent on stdin" grep -qF "SETUPKEY-1234" "$LOG/ssh.stdin.1"
  check "enrol ($mode): StrictHostKeyChecking=yes" grep -qx 'StrictHostKeyChecking=yes' "$LOG/ssh.argv"
  check "enrol ($mode): pinned known_hosts used" grep -qxF "UserKnownHostsFile=$KH" "$LOG/ssh.argv"
  check "enrol ($mode): never StrictHostKeyChecking=no" sh -c '! grep -q "StrictHostKeyChecking=no" "$1"' _ "$LOG/ssh.argv"
  check "enrol ($mode): never /dev/null known_hosts" sh -c '! grep -q "/dev/null" "$1"' _ "$LOG/ssh.argv"
  check "enrol ($mode): netbird up not given --setup-key" sh -c '! grep -q -- "--setup-key \"" "$1"' _ "$LOG/ssh.stdin.1"
  check "enrol ($mode): no '|| true' after netbird up" sh -c '! grep -A2 "netbird up" "$1" | grep -q "|| true"' _ "$LOG/ssh.stdin.1"
done
unset ROUTER_PASSWORD

# Execute the remote bootstrap locally (it only does mktemp/read/printf) with a
# stand-in script, to prove the key lands in a 0600 file and nowhere else.
reset_log
run_enrol || true
BOOT="$(tail -n 1 "$LOG/ssh.argv.1")"
{
  head -n 2 "$LOG/ssh.stdin.1"
  cat <<'PROBE'
printf 'FILE=%s\n' "$NB_SECRET_FILE"
printf 'MODE=%s\n' "$(ls -l "$NB_SECRET_FILE" | cut -c1-10)"
printf 'URL=%s\n' "$NETBIRD_MGMT_URL"
printf 'ENVKEY=%s\n' "$(env | grep -c SETUPKEY)"
cat "$NB_SECRET_FILE"
rm -f "$NB_SECRET_FILE"
PROBE
} > "$W/probe.in"
sh -c "$BOOT" < "$W/probe.in" > "$W/probe.out" 2>&1
check "bootstrap: key file is mode 600" grep -qx 'MODE=-rw-------' "$W/probe.out"
check "bootstrap: key file holds the exact key" grep -qxF "$KEY" "$W/probe.out"
check "bootstrap: URL exported" grep -qxF "URL=$URL" "$W/probe.out"
check "bootstrap: key not in the environment" grep -qx 'ENVKEY=0' "$W/probe.out"
check "bootstrap: key file is under /tmp" grep -q '^FILE=/tmp/nb-secret\.' "$W/probe.out"
check "bootstrap: no shell injection from the key" test ! -e "$W/pwned"

# --- verify.sh: values never in argv ---------------------------------------------------
reset_log
VERIFY_URLS="http://100.64.0.1/ 'x';id" VERIFY_IPS="100.64.0.2" "$ROOT/scripts/verify.sh" >"$LOG/out" 2>&1 || fail "verify: runs"
check "verify: VERIFY_URLS not in ssh argv" sh -c '! grep -qF "100.64.0.1" "$1"' _ "$LOG/ssh.argv"
check "verify: VERIFY_URLS sent on stdin" grep -qF "100.64.0.1" "$LOG/ssh.stdin.1"

# --- install-netbird.sh: checksum verification ----------------------------------------------
REL="$W/release"; mkdir -p "$REL/src"
printf '#!/bin/sh\necho fake netbird\n' > "$REL/src/netbird"
tar -czf "$REL/netbird_9.9.9_linux_armv6.tar.gz" -C "$REL/src" netbird
sum() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
GOOD="$(sum "$REL/netbird_9.9.9_linux_armv6.tar.gz")"
export FAKE_RELEASE="$REL" NETBIRD_VERSION=9.9.9 NETBIRD_ARCH=armv6

run_install() { "$ROOT/scripts/install-netbird.sh" >"$LOG/out" 2>&1; }

reset_log
check "install: fails closed when the checksums file is missing" sh -c '! "$1/scripts/install-netbird.sh" >/dev/null 2>&1' _ "$ROOT"
check "install: nothing sent to the router without checksums" test ! -e "$LOG/ssh.argv"

reset_log
printf '%s  netbird_9.9.9_linux_arm64.tar.gz\n' "$GOOD" > "$REL/netbird_9.9.9_checksums.txt"
check "install: fails closed when the tarball has no checksum entry" sh -c '! "$1/scripts/install-netbird.sh" >/dev/null 2>&1' _ "$ROOT"
check "install: nothing sent without a checksum entry" test ! -e "$LOG/ssh.argv"

reset_log
printf '%s  netbird_9.9.9_linux_armv6.tar.gz\n' "$(printf '%064d' 0)" > "$REL/netbird_9.9.9_checksums.txt"
check "install: fails closed on checksum mismatch" sh -c '! "$1/scripts/install-netbird.sh" >/dev/null 2>&1' _ "$ROOT"
check "install: nothing sent on mismatch" test ! -e "$LOG/ssh.argv"

reset_log
printf '%s  netbird_9.9.9_linux_armv6.tar.gz\n%s  netbird_9.9.9_linux_arm64.tar.gz\n' "$GOOD" "$(printf '%064d' 1)" > "$REL/netbird_9.9.9_checksums.txt"
if run_install; then ok "install: succeeds with a matching checksum"; else fail "install: succeeds with a matching checksum"; cat "$LOG/out"; fi
check "install: binary pushed to router after verification" grep -qF 'cat > /tmp/netbird' "$LOG/ssh.argv"

reset_log
check "install: NETBIRD_SHA256 pin mismatch fails closed" \
  sh -c '! NETBIRD_SHA256="$2" "$1/scripts/install-netbird.sh" >/dev/null 2>&1' _ "$ROOT" "$(printf '%064d' 2)"

# --- configure-firewall.sh: opt-in REJECT ----------------------------------------------------
reset_log
check "firewall: rejects bad ROUTER_ZONE_INPUT" sh -c '! ROUTER_ZONE_INPUT="ACCEPT; id" "$1/scripts/configure-firewall.sh" >/dev/null 2>&1' _ "$ROOT"
reset_log
ROUTER_ZONE_INPUT=REJECT "$ROOT/scripts/configure-firewall.sh" >"$LOG/out" 2>&1 || fail "firewall: runs"
check "firewall: REJECT is passed to the router" grep -qx 'REJECT' "$LOG/ssh.stdin.1"

# --- CI: every GitHub Action is pinned to a full commit SHA -----------------------------------
check "ci: workflows use actions" grep -qE '^[[:space:]]*-?[[:space:]]*uses:' "$ROOT"/.github/workflows/*.yml
check "ci: every uses: is pinned to a 40-hex commit SHA" sh -c \
  '! grep -hE "^[[:space:]]*-?[[:space:]]*uses:" "$@" | grep -vE "uses:[[:space:]]*[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}([[:space:]]|\$)"' \
  _ "$ROOT"/.github/workflows/*.yml

printf '\n%d passed, %d failed\n' "$PASSES" "$FAILS"
[ "$FAILS" -eq 0 ]
