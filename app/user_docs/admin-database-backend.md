---
title: "Admin guide: the database backend"
summary: Where your instance keeps its application state, how to move it between DuckDB and Postgres from the admin page, and how to cancel or follow a migration.
section: For admins
order: 30
audience: admin
---

{{ brand }} keeps its application state (users, groups, grants, audit log,
settings) in one of three places:

- **DuckDB (on-VM file)**: a file on the instance's disk.
- **Side-car Postgres (container)**: a Postgres container running next to the
  app.
- **Managed cloud Postgres**: a Postgres service you provide.

Several features need a Postgres backend. The pages that say so in this guide
are available once you have moved off DuckDB.

## Move to another backend

1. Open the [Database backend](/admin/database) admin page.
2. **Current state** shows the backend in use and the connection URL with the
   password hidden.
3. Under **Migrate to another backend**, pick one of the offered targets, for
   example **Enable side-car Postgres**, and confirm.
4. A progress card follows the job. A host service copies the data, restarts the
   app on the new backend and checks row counts. This usually takes a few minutes
   and longer when the audit log is large.
5. When the card reports the migration as complete, reload the page and check
   that **Current state** shows the new backend.

For a managed cloud Postgres you also paste its connection string. Moving back
to DuckDB is not supported from this page.

The same steps are available from the CLI:

```bash
agnes admin db state
agnes admin db migrate side_car
agnes admin db migrate cloud
agnes admin db job <job_id>
agnes admin db cancel <job_id>
```

Recovery points depend on the move. Moving from DuckDB to side-car Postgres
keeps a gzipped snapshot of the DuckDB file on the instance first. Moving from
side-car to cloud Postgres keeps a dump of the side-car database. A direct move
from DuckDB to cloud Postgres takes no snapshot, but the DuckDB file itself is
never deleted by a migration.

## Cancel a migration

You can cancel a migration while it is still copying data. The instance then
stays on the backend it had before and nothing is changed. Once the app has
been switched to the new backend, cancel is refused with a conflict error,
because the migration has already completed. Do not edit configuration files by
hand to undo it. Moving from side-car to cloud Postgres, or back, is another
migration from this page. Returning to DuckDB is not available from the page;
ask your operator. Going back from the host resumes the old DuckDB file as it
was at cutover, so anything written to Postgres since then is not carried over.

## If a migration looks stuck

The host service reports progress every few seconds. If a running job reports
nothing for about two minutes, it is marked failed and you can start a new one.
If the card keeps showing **Host applier** with an old "last tick", the host
service itself has stopped. That needs someone with shell access to the
instance; your operator can restart it.

## For operators

Host-level steps (provisioning a managed Postgres, restoring the DuckDB
snapshot, rotating the Postgres password, installing the host service) are in
the operator runbook `docs/postgres-cutover-runbook.md` of the Agnes
repository, which is not served by the instance.
