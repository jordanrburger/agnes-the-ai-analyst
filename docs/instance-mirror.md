# Instance mirror

A target instance (staging) pulls finished sessions and Brain outputs from a
source instance (production) on a schedule, so it holds the same data without
paying to analyse it again. Admin guide: `app/user_docs/instance-mirror.md`
(`/documentation/instance-mirror`). Glossary: *Instance mirror*.

## Shape

- **Source: read-only export.** `app/api/admin_instance_mirror.py` serves
  `GET /api/instance-mirror/manifest`, `/rows`, `/children` and
  `/eligible`. Only a service account token carrying the `read:instance-mirror`
  scope reaches them (`app/auth/token_scopes.py`); while super admin mode is on
  the account must also hold transcript access
  (`require_service_transcript_access`). Every page writes one
  `instance_mirror.export` audit row with the entity, page kind and row count.
- **Target: worker job `instance-mirror-sync`.** The scheduler enqueues it every
  `instance_mirror.interval_minutes` once `instance_mirror.source_url` is set and
  the vault row `instance_mirror/token` holds the source's token
  (`src/instance_mirror/sync.py`). A run holds an advisory lock, pages each root
  entity from its cursor (minus a 15-minute overlap), fetches the children of
  every page, maps references and upserts the page in one transaction. A daily
  reconcile pages through `/eligible` and deletes copies the source no longer
  lists (for every kind, also one no longer in `entities`), and the evidence rows
  of copied proposals whose session became private; for the selected kinds it
  also backfills, by id, rows the source lists that the target lacks (a session
  rated or made public after the cursor passed it) and re-copies roots whose
  eligible child rows are missing. A reset deletes copies only
  after the source answered; a reset or reconcile that finds a run in progress
  waits and retries. Selecting checks or open questions in `entities` brings
  the kinds they link to.
- **State** (Postgres only, `src/repositories/instance_mirror_pg.py`, revision
  `261203_instance_mirror`): `instance_mirror_cursors`, `instance_mirror_people`
  (source user id to target user id, so an email change does not split a
  person), `instance_mirror_runs` (the last 50 reports) and
  `instance_mirror_samples` (released copies).

## Wire format

`src/instance_mirror/entities.py` lists every entity with an explicit column
list, its key, its reference columns and its eligibility predicate; there is no
`SELECT *`. Roots are paged by `(change time, key)`; children are fetched per
batch of 50 roots. `src/instance_mirror/wire.py` encodes references on the
source and resolves them on the target:

| Reference | On the wire | On the target |
|---|---|---|
| user id | the person's email, plus `people[email]` with the source id, name and kind | the mapped account, else the account with that email (any case), else a new account through `app/auth/provisioning.py::ensure_user` for a person (`kind = human`); never an inactive stub |
| group id | the group name | the group with that name, else a new empty group |
| agent id | `owner email|slug` | the owner's agent with that slug, else nothing (rows that need it are skipped and counted) |
| domain id | the slug | the domain with that slug, else a new domain |
| scope string | its parts, each encoded as above | rebuilt with target ids |
| client identity | `(kind, value)` | the identity with that natural key, else a new one |

Row ids (`chat_`, `msig_`, `mem_`, `prop_` and the rest) are random and kept as
they are. The facets ledger hash `v<ver>:r<revision>:<owner>#t<sha>` is rewritten
with the target owner id, so the target sees the copy as already analysed.
`session_classification_history` takes a target id and keeps the owner each rating was made for, mapped like any user id; a source too old to send that owner leaves the copy without one. `projected_revision` is not
copied: the target projects each copied telemetry session itself (no model call),
so the person's session list shows it; deleting a copy also deletes those projected usage rows. A bump of `WIRE_VERSION` makes a target
on the old version refuse the source.

## Eligibility (source side)

Never copied: chats with `private_since`, `memory_off` or a Brain Score run;
telemetry sessions with a `private_client_sessions` row or `owner_source =
'client'`; sessions whose effective sensitivity decision is not `normal` or that
were purged; while the source rates sessions (`session_analysis.sensitivity`),
telemetry sessions not rated yet; memory items with `private_source_at`; open questions and their placements
whose wording no eligible signal carries any more; Brain Score test rows
(`test_run_id`); signals and proposal evidence from a session that is not
eligible; rows that are themselves copies. A session is copied once it is
settled: telemetry when the facets ledger matches its revision and owner, chat
when its facets were extracted after its last message.

## Start date (`instance_mirror.since`)

The target reads `instance_mirror.since` (an ISO date or datetime, UTC when no
zone is given) on every run and sends it as `since` on `/rows`, `/children` and
`/eligible`; the source applies it in SQL, so older rows never leave it. Empty
means no limit. The manifest lists `since` in `filters`; a target with `since`
set refuses a source that does not, so an old source never sends all history.
An invalid value stops runs and shows as `since_error` in the status.

- **Limited:** the roots with a `window` predicate in `entities.py`:
  `client_sessions` by `coalesce(last_event_at, last_received_at)`,
  `chat_sessions` by `coalesce(last_message_at, started_at)`, and
  `memory_signals` whose chat or telemetry session is outside the window
  (signals from other sources always pass). Every child of those roots (events,
  messages, facets, classification, ledger, captures, fast-path decisions,
  embeddings, placements) follows its root.
- **Not limited:** memory items and their revisions, proposals with their
  evidence, checks, company decisions, open questions and question groups, and
  the domains, groups and people they reference. Proposal evidence and item
  revisions may name a session outside the window; the quote and statement come
  over with the knowledge, the session does not. Open questions still need an
  eligible signal on the source, not one inside the window. The existing privacy
  rules apply to all of it unchanged.
- **Reconcile:** deletion compares copies against `/eligible` without `since`,
  so copies outside the window are never deleted for that reason; a session that
  became private is still removed. Backfill asks `/eligible` with `since`, so it
  only fills gaps inside the window.
- **Changing it:** moving `since` later keeps every copy made before until
  `agnes admin mirror reset`. Moving it earlier does not rewind the cursors: the
  daily reconcile backfills the newly included rows (up to 5,000 per kind per
  day), or a reset copies them at once.

## The copy marker and the cost gate

Every copied row of `client_sessions`, `chat_sessions`, `session_facets`,
`memory_signals`, `memory_items`, `improvement_proposals`,
`memory_open_questions`, `company_decisions` and `memory_checks` carries
`mirrored_from` (the source's instance id); children belong to their root. A
worker kind that calls a model or contacts a person must not pick a marked row:
its candidate query adds `src.instance_mirror.gate.own_sql` (raw SQL) or
`own_clause` (Core), or `own_thread_sql`/`own_thread_clause` for tables keyed by
`(source, thread_id)` without the column. Session-keyed gates also let through a
row listed in `instance_mirror_samples`, which `agnes admin mirror sample add`
fills for a deliberate paid re-run. Reset deletes every marked row and the
cursors; people and groups the mirror created stay.

## Verifying

Two local instances with `verify-agnes-app` (`AGNES_VERIFY_PORT`): seed the
source, mint a scoped service account token, set the target's
`instance_mirror.source_url` and token, run `agnes admin mirror run`, compare
counts per table, run every Brain worker kind on the target and check that
`llm_calls` has no row whose subject is a copy.
