# Runbook: the travel router is lost, stolen or seized

The router holds a NetBird identity (`/etc/netbird` — its WireGuard private
key and peer login) and is a member of whatever groups you put it in. Whoever
has it can reach everything those groups can reach until you cut it off. Work
through this list in order; the first three steps are the urgent ones.

## 1. Delete the peer in NetBird (minutes matter)

Dashboard → **Peers** → find the router (hostname, or its `100.x` address) →
**Delete**. This revokes its WireGuard key on the management server; other
peers drop it on their next sync.

API equivalent (from a trusted machine, token in an env var):

```sh
curl -fsS -H "Authorization: Token $NETBIRD_API_TOKEN" "$NETBIRD_API_URL/peers"   # find the id
curl -fsS -X DELETE -H "Authorization: Token $NETBIRD_API_TOKEN" "$NETBIRD_API_URL/peers/<peer-id>"
```

If you cannot delete it yet (e.g. you want to keep it for investigation),
at least remove it from every group so no policy matches it, and **expire its
login**: in the peer's settings enable *Login expiration* and log it out.
Note that NetBird applies login expiration to peers registered by a user
(SSO); a peer enrolled with a setup key may not be affected, so for a
setup-key peer deleting it is the reliable cut-off.

## 2. Revoke and rotate setup keys

Dashboard → **Setup Keys**:

- Revoke the key used to enrol the router, and **any reusable key** that was
  ever stored on or typed into it (shell history, env files, scripts).
- From now on use **one-off** keys (usage limit 1) with a short expiry; that
  way a leaked key is already useless after enrolment.
- Check **Peers** for unexpected recent additions — a leaked reusable key
  could have been used to enrol other devices. Delete any you don't
  recognise.

## 3. Rotate credentials the router knew

- **Router root / GL.iNet admin password** — if the same password is used
  anywhere else (another router, your password manager's shared entry, a
  `ROUTER_PASSWORD` env file), change it there.
- **NetBird API tokens** that were ever on the router or used by the MCP
  server on a machine that travelled with it.
- **Wi-Fi passphrases** of networks the router stored (home network used as
  repeater upstream, etc.), and any VPN/WireGuard/PPPoE credentials in
  `/etc/config/network` / `/etc/config/wireless`.

## 4. Check what can still be reached

- **Policies:** review every policy that referenced the router's groups;
  delete groups or rules that existed only for it.
- **Routes / network resources:** if the router was a routing peer for a
  subnet or network resource, remove it from the route/resource.
- **SSH authorized keys:** the router's `/etc/dropbear/authorized_keys` lists
  keys that could log into it — those keys are not compromised by losing the
  router, but if you ever copied a *private* key onto it, revoke that key
  everywhere (servers' `authorized_keys`, GitHub, etc.).
- On machines that trusted the router, remove its entry from
  `ROUTER_KNOWN_HOSTS` (`ssh-keygen -R <host> -f <file>`) so a replacement
  router has to be pinned deliberately.

## 5. Look for activity

- NetBird dashboard → **Activity**: logins, peer additions, policy changes
  around and after the loss.
- Logs of services the router could reach (SSH auth logs, reverse proxy
  logs) for the router's `100.x` address.

## 6. If the router is recovered

Treat it as untrusted: factory-reset (or re-flash) it, set a new root
password, re-pin its new host key (`scripts/pin-router.sh`), and enrol it
again with a **new one-off** setup key.

## Before it happens

- Use one-off setup keys only.
- Enable peer login expiration where it applies (see step 1), and know where
  to find the router's peer id quickly.
- Put the router in a dedicated group with the narrowest policies that work.
- Set `ROUTER_ZONE_INPUT=REJECT` so mesh peers can't reach the router's admin
  UI, and use a router password not used anywhere else.
