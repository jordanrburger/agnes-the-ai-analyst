# Protected identity

Operator playbook for marking a service account so that an admin of the
instance cannot casually take it away. Use it for the one account an operator
keeps on an instance, for example one that pulls aggregate operational data.

A **protected identity** refuses, with `409` and `error: protected_identity`
on the REST API and the CLI commands that call it:

- deactivating it (`PATCH /api/admin/service-accounts/{id}`,
  `PATCH /api/users/{id}`, `POST /api/users/{id}/deactivate`);
- deleting it (`DELETE /api/users/{id}`, soft or `?hard=true`);
- removing it from any group, or deleting a group it belongs to.

Each refusal is written to the audit log as `identity.protected_refused`
(actor, target, attempted action, route); marking and releasing write
`identity.protected` and `identity.released`.

## What it protects, and what it does not

The mark protects the account's existence, not its authority or its tokens.
An admin can still revoke its tokens, mint new ones, change the grants of the
groups it belongs to, remove tables from the data package it reads, or switch
the feature that uses it off. That is intended: the instance's admins stay in
control of what the account can reach, and the feature switch is the customer's
consent control. Token and grant changes show up in the audit log as usual
(`token.create` rows for the account carry `protected: true`).

## Who can set or clear the mark

Only someone with a shell on the host. No API route or CLI command writes it,
and no instance setting, so an instance admin can neither add nor remove it.
Run the script inside the app container:

```bash
docker compose exec app python -m scripts.managed_identity protect --email <slug>@service.local --label <operator-label>
docker compose exec app python -m scripts.managed_identity release --email <slug>@service.local
docker compose exec app python -m scripts.managed_identity list
```

- `protect` only accepts a service account (`kind='service'`), is idempotent,
  and re-running it with another label relabels the account. `--label` is 1 to
  64 letters, digits, `.`, `_` or `-`; it appears in the audit row, never in an
  API response.
- `release` restores normal behaviour at once. It is the break-glass for
  retiring the account.
- Protection is Postgres-only. On the DuckDB app-state backend the script
  exits 2 and nothing can be protected. The script prints no secrets.
- Audit rows from the script have no user and `client_kind` `system`; their
  params carry the account email, the label and the operating-system user that
  ran it.
