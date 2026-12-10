#!/bin/sh
# Shared helpers for GL.iNet + NetBird scripts. POSIX sh (router and laptop).
# shellcheck shell=sh
set -eu

log()  { printf '%s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

NL='
'

# router_known_hosts — path of the pinned known_hosts file for the router.
# Override with ROUTER_KNOWN_HOSTS. Created by scripts/pin-router.sh.
router_known_hosts() {
  printf '%s\n' "${ROUTER_KNOWN_HOSTS:-${XDG_CONFIG_HOME:-$HOME/.config}/netbird-gl-inet/known_hosts}"
}

# router_host_pattern — the name ssh looks up in known_hosts for this router.
router_host_pattern() {
  if [ "${ROUTER_SSH_PORT:-22}" = "22" ]; then
    printf '%s\n' "$ROUTER_HOST"
  else
    printf '[%s]:%s\n' "$ROUTER_HOST" "$ROUTER_SSH_PORT"
  fi
}

# require_router_pin — fail closed unless the router's host key is pinned.
require_router_pin() {
  kh="$(router_known_hosts)"
  if [ ! -s "$kh" ]; then
    die "no pinned host key for the router (expected $kh). Run ./scripts/pin-router.sh first (or set ROUTER_KNOWN_HOSTS)."
  fi
  if command -v ssh-keygen >/dev/null 2>&1; then
    ssh-keygen -F "$(router_host_pattern)" -f "$kh" >/dev/null 2>&1 \
      || die "$kh has no pinned key for $(router_host_pattern). Run ./scripts/pin-router.sh for this host/port."
  fi
}

# ssh_to_router — run a command on the router.
# Honours ROUTER_HOST, ROUTER_USER, ROUTER_PASSWORD (optional), ROUTER_SSH_PORT,
# ROUTER_KNOWN_HOSTS. The router's host key must be pinned (pin-router.sh):
# StrictHostKeyChecking=yes against the pinned file, never TOFU or /dev/null.
ssh_to_router() {
  : "${ROUTER_HOST:?set ROUTER_HOST}"
  : "${ROUTER_USER:=root}"
  : "${ROUTER_SSH_PORT:=22}"
  case $ROUTER_SSH_PORT in ''|*[!0-9]*) die "ROUTER_SSH_PORT must be a number" ;; esac
  case $ROUTER_HOST in -*|*[!A-Za-z0-9.:_-]*) die "ROUTER_HOST contains unexpected characters" ;; esac
  require_router_pin
  kh="$(router_known_hosts)"

  if [ -n "${ROUTER_PASSWORD:-}" ]; then
    need sshpass
    sshpass -e ssh -o ConnectTimeout=8 -o StrictHostKeyChecking=yes \
      -o "UserKnownHostsFile=$kh" -p "$ROUTER_SSH_PORT" \
      "${ROUTER_USER}@${ROUTER_HOST}" "$@"
  else
    # shellcheck disable=SC2029 # "$@" is intentionally expanded client-side as the remote command
    ssh -o ConnectTimeout=8 -o StrictHostKeyChecking=yes \
      -o "UserKnownHostsFile=$kh" -p "$ROUTER_SSH_PORT" \
      "${ROUTER_USER}@${ROUTER_HOST}" "$@"
  fi
}

# ssh_router_script [--secret VAR] [VAR...] < script
#
# Run a script (read from this function's stdin) on the router with `sh -s`,
# passing values WITHOUT putting them in any argv (local or remote) and without
# interpolating them into shell code:
#   * each VAR's value is sent as one line on ssh's stdin, read on the router
#     with `IFS= read -r VAR` and exported to the script;
#   * a --secret VAR is written on the router to a mode-0600 file created by
#     mktemp under /tmp (umask 077) and only its path is exported as
#     NB_SECRET_FILE. The script must delete it (trap ... EXIT).
# Values must not contain newlines.
ssh_router_script() {
  secret=''
  if [ "${1:-}" = "--secret" ]; then
    secret="${2:?--secret needs a variable name}"
    shift 2
  fi
  boot=''
  for v in ${secret:+"$secret"} "$@"; do
    case $v in ''|[0-9]*|*[!A-Za-z0-9_]*) die "bad variable name: $v" ;; esac
    eval "val=\${$v:-}"
    case $val in *"$NL"*) die "$v must not contain a newline" ;; esac
  done
  if [ -n "$secret" ]; then
    # shellcheck disable=SC2016 # expanded on the router, not here
    boot='umask 077; NB_SECRET_FILE=$(mktemp /tmp/nb-secret.XXXXXX) || exit 1; IFS= read -r s || { rm -f "$NB_SECRET_FILE"; exit 1; }; printf "%s\n" "$s" > "$NB_SECRET_FILE" || { rm -f "$NB_SECRET_FILE"; exit 1; }; s=; unset s; umask 022; export NB_SECRET_FILE; '
  fi
  for v in "$@"; do
    boot="${boot}IFS= read -r $v || exit 1; export $v; "
  done
  boot="${boot}exec sh -s"
  {
    # printf is a shell builtin: the values never appear in a process argv.
    for v in ${secret:+"$secret"} "$@"; do
      eval "printf '%s\n' \"\${$v:-}\""
    done
    cat
  } | ssh_to_router "sh -c '$boot'"
}

export_sshpass_env() {
  # sshpass -e reads SSHPASS
  if [ -n "${ROUTER_PASSWORD:-}" ]; then
    export SSHPASS="$ROUTER_PASSWORD"
  fi
}

# fetch_secret NAME — print a secret to stdout. Override with your own
# mechanism (password manager, vault CLI, etc.). Default: fail loudly.
fetch_secret() {
  name="$1"
  die "fetch_secret '$name' not implemented — export the value yourself before running this script"
}

require_env() {
  # require_env VAR [VAR...]
  for v in "$@"; do
    eval "val=\${$v:-}"
    [ -n "$val" ] || die "environment variable $v is required"
  done
}
