# Runbook: Maintainer access

An admin can give a person access to the aggregate `agnes_ops_*` tables
without making them an admin. Agree this access with the organization that
owns the instance first. App-state must use Postgres.

The tables contain daily totals and bounded recent lists with opaque ids.
They contain no account ids, e-mail addresses or message text. Short labels
may identify people, and on an instance with one active person a day's totals
are that person's numbers. See [Maintainer access](../../SECURITY.md#maintainer-access)
and [RBAC](../RBAC.md#maintainer-ops-tables-the-agnes-ops-package).

## Enable access

1. An admin enables *Maintainer operating numbers* (`features.maintainer_ops`)
   in `/admin/server-config`. The operator restarts the app to seed the package,
   table registrations and empty `Maintainer` group.
2. The person signs in with their own account. An admin adds that account to
   `Maintainer` on the Access page, or through the CLI:

   ```bash
   agnes admin group add-member Maintainer reader@example.com
   ```

3. The person uses `agnes catalog --json`, `agnes schema <table>` and
   `agnes describe <table> -n 5` to discover the tables, then queries them with
   `agnes query`. Queries run on the server; `agnes pull` never downloads these
   tables. Chat and agent sessions cannot read them.

## Revoke access

An admin removes the person from `Maintainer`, revokes the group's grant, or
turns off `features.maintainer_ops`. Turning it off blocks table queries at
once, including admin queries. A later restart also unregisters the tables.
Account deactivation, deletion and token revocation remain ordinary admin
operations. Each query is recorded in the audit log under the reader's identity.

This switch controls human queries only. The independent [Ops export](../observability.md#ops-export)
reads the aggregates in the worker; to stop that export, switch off
`ops_export.enabled` or clear its token.
