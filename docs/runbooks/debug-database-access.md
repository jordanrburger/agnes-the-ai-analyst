# Runbook: a read-only debug login for an instance's Postgres

For an operator or an agent who needs to look at the operational state of an
instance (SharePoint sync lag, stuck jobs, extraction runs, sync state) without
the app's own database user. It exists on every instance that runs the
Postgres app-state backend, because the migration that creates it ships with
the release.

Read [querying-production-db.md](querying-production-db.md) first: the same
rules apply to every query you run here.

## What the login can see

Only the views in the schema `agnes_debug`. The role `agnes_debug_ro` has no
privilege on any table in `public`.

| View | What it answers |
|---|---|
| `sp_drives` | Per drive: content backlog (`content_backlog`), last content and ACL sync, walk times, cursor fingerprints, lease epochs |
| `jobs` | Job kind, status, attempts, lease, connection and drive of the payload, error class |
| `extraction_runs` | Run status, phase, checkpoint age, files seen and done, shards |
| `sync_state`, `sync_history` | Table sync state, wait state of the disk guard, error class |
| `sp_file_bindings`, `sp_acl_sets`, `sp_membership_snapshots`, `sp_directory_sync`, `sp_site_group_snapshots`, `sharepoint_connection_state`, `sharepoint_crawl_items` | SharePoint access state, as counts and statuses |
| `corpus_file_counts`, `corpus_event_counts` | Indexed files per collection and status; add, change and delete events per day |
| `source_connections`, `process_restart_requests`, `admin_queue_backlog` | Connection names, restart requests, queue sizes |
| `pg_activity`, `table_stats` | Sessions without query text, table sizes and vacuum state |

What the views leave out on purpose: file and folder names, document and chat
text, e-mail addresses, tokens and secrets, job payloads and results, error
text (only its exception class is kept), cursors (only a fingerprint), and
per-file rows. Compare a fingerprint between two samples to see whether a
cursor moved.

## Get a login

Run inside the app container on the instance. For a fleet instance and for an
instance outside the fleet that means SSH through the IAP tunnel first.

```bash
docker compose exec app python -m scripts.debug_access grant --name martin --hours 8
```

It prints the login, a password that is shown once, the expiry and a connect
line. Put the password in 1Password. A login lives at most 72 hours, allows two
connections and runs every session read-only with a 30 s statement timeout.
Expired logins are dropped by the next `grant` or `list`.

Connect with the host name, not the loopback socket. The loopback socket of the
Postgres container trusts every local user, so it skips the password and the
expiry:

```bash
docker compose exec postgres psql -h postgres -U <login> -d agnes
```

```sql
SELECT connection_id, drive_id, content_backlog, content_synced_at
FROM agnes_debug.sp_drives;
```

`python -m scripts.debug_access list` shows the logins and their sessions;
`python -m scripts.debug_access revoke <login>` drops one now.

## One more table, for one session

When the views do not answer the question:

```bash
docker compose exec app python -m scripts.debug_access grant --name martin --hours 4 \
  --extra sp_walk_reads --reason "why this table is needed"
```

The table is readable by that login only and the grant goes with the login. The
reason is stored on the role (`list` shows it) and in the command's log line.
Tables with content or secrets are refused: chat, memory, artifacts, users,
tokens, secrets, LLM calls, `corpus_chunks`, the audit log and similar. Anything
that needs those goes through the instance's operator, not through this login.

## Add a view for a new table

A table added later is invisible to the role. To make it debuggable, add a view
in a new migration, with `GRANT SELECT` for `agnes_debug_ro`, and keep to the
rules above: no free text, no names, aggregates where a row would identify a
file or a person. `tests/db_pg/test_debug_role_surface.py` fails when a view
exposes a column that looks like content or a secret.

## Restoring a dump into a fresh cluster

`pg_dump` keeps the grants to `agnes_debug_ro` but not the role. Restoring into
a cluster that never ran the migration reports an error for those lines, and
`pg_restore` exits non-zero. The dump contents are intact. The next application
start recreates the role and the views. The nightly restore canary restores
into the same cluster, where the role exists.
