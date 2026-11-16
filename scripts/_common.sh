#!/bin/sh
# Shared helpers for GL.iNet + NetBird scripts. POSIX sh (router and laptop).
# shellcheck shell=sh
set -eu

log()  { printf '%s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

# ssh_to_router — run a command on the router.
# Honours ROUTER_HOST, ROUTER_USER, ROUTER_PASSWORD (optional), ROUTER_SSH_PORT.
ssh_to_router() {
  : "${ROUTER_HOST:?set ROUTER_HOST}"
  : "${ROUTER_USER:=root}"
  : "${ROUTER_SSH_PORT:=22}"

  SSH_OPTS="-o ConnectTimeout=8 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p ${ROUTER_SSH_PORT}"

  if [ -n "${ROUTER_PASSWORD:-}" ]; then
    need sshpass
    # shellcheck disable=SC2086
    sshpass -e ssh $SSH_OPTS "${ROUTER_USER}@${ROUTER_HOST}" "$@"
  else
    # shellcheck disable=SC2086
    # shellcheck disable=SC2029 # "$@" is intentionally expanded client-side as the remote command
    ssh $SSH_OPTS "${ROUTER_USER}@${ROUTER_HOST}" "$@"
  fi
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
