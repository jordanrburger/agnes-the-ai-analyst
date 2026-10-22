# Runbook: set up the maintainer service account

For the **operator** (whoever runs the host), together with an admin of the
organization that owns the instance. Done once per instance, then token
rotation. An instance run by its own organization needs none of this unless it
wants an operator-side reader of its own.

What it sets up: a service account the operator uses to pull the
`agnes_ops_*` tables, which are operating numbers about how the instance runs:
mostly totals per day, plus a few lists of recent calls and sessions with
opaque ids. No account id, e-mail address or prompt, message, title, body or
query text. Short labels pass a filter that accepts any short identifier-like
text, opaque ids can be matched against logs the operator holds, and on an
instance with one active person a day's totals are that person's numbers. The
instance sends nothing; the operator pulls. Background:
[`observability.md`](../observability.md#maintainer-ops-tables--operating-numbers-pulled-by-the-operator),
[`RBAC.md`](../RBAC.md#maintainer-ops-tables-the-agnes-ops-package).

## Before you start

- The organization that owns the instance has agreed to it. The instance does
  not record the agreement, so keep it where your contract records live.
- App-state is Postgres. The switch does nothing on DuckDB and service
  accounts answer a typed `501` there.
- An admin of the organization can sign in to the web UI: minting a token
  needs an interactive session.
- You have a root shell on the host for the restart and the protection step.

## Steps

1. **Turn the switch on.** An admin turns on *Maintainer operating numbers*
   (`features.maintainer_ops`) in `/admin/server-config`, then the operator
   restarts the app. The package and the empty `Maintainer` group are seeded at
   startup, so nothing exists until that restart.

2. **Create the service account**, as an admin signed in with the CLI:

   ```bash
   agnes admin service-account create "Maintainer ops" --slug maintainer-ops
   ```

   The account gets the address `maintainer-ops@service.local` and is never in
   the `Admin` group.

3. **Add it to the `Maintainer` group:**

   ```bash
   agnes admin group add-member Maintainer maintainer-ops@service.local
   ```

4. **Mint a token in the web UI.** Open `/admin/users`, find the account under
   *Service accounts* and choose *Mint token* from its row actions: a name, a
   lifetime of at most 365 days. The token is shown once. Keep it in your own
   secret store, never on the instance. `agnes admin service-account token`
   does not work here: `agnes auth login` stores a PAT, and a PAT-authenticated
   admin is refused with a typed `403`, because durable credentials are only
   minted from an interactive session.

5. **Protect the account**, on the host. The commands, the refusals and the
   audit rows are in [`protected-identity.md`](protected-identity.md); for this
   account:

   ```bash
   docker compose exec app python -m scripts.managed_identity protect \
     --email maintainer-ops@service.local --label maintainer
   ```

   After that an organization admin can no longer deactivate the account,
   delete it or remove it from a group. Read *What it protects, and what it does not* in that
   runbook: an admin can still revoke the account's tokens, mint one of their
   own, change the grants of its groups, remove tables from the package or turn
   the switch off, and that is the organization's consent control. Each leaves
   audit rows.

6. **Check the pull works**, from wherever the operator reads:

   ```bash
   curl -s -X POST "https://<instance>/api/query" \
     -H "Authorization: Bearer $MAINTAINER_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"sql": "SELECT COUNT(*) FROM agnes_ops_users_summary"}'
   ```

   A `403`, or an error saying the table is not available, means the account
   is not yet in `Maintainer`, the grant was revoked, or the switch is off or
   was turned on without a restart. The query appears in the audit log as an
   internal query by `maintainer-ops@service.local`.

## Rotating the token

Tokens expire within 365 days. Mint the new token in the web UI first, switch
the operator's reader to it, then revoke the old one. A token an admin revokes
stops working at once, so a pull that fails with `401` may mean the organization
revoked it; ask before minting another.

## Switching it off

An admin turns `features.maintainer_ops` off. It applies at once: the tables
are no longer available and nothing can query them, admins included; the next
restart also unregisters them. The service account, its tokens, the `agnes-ops` package and the
`Maintainer` group stay, and grant nothing. To retire the account entirely,
release the protection on the host
([`protected-identity.md`](protected-identity.md)), then an admin deactivates or
deletes it like any other service account.

## What the organization can see

The account is listed on `/admin/users` under *Service accounts* with its
token count, when it was last used and its soonest expiry, every pull is in the
audit log, and so are the marking and any release of the protection. An admin
can revoke the account's tokens, revoke the seeded grant, remove tables from the
package, leave the group empty or turn the switch off. Other things the operator does in a
shell on the host are not recorded in the app.
