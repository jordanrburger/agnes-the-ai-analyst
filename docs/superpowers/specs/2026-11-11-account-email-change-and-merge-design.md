# An account survives a change of its email at the identity provider

Status: design, 2026-11-11. Decisions marked **(user)** were made by the person
this was built for; **(my call)** marks a choice made in the design that they
can override; everything else is a fact about the codebase or a consequence.

## Why

Organisations convert people's accounts at the identity provider (IdP) all
the time. The typical case is a contractor who becomes an employee: the IdP
changes the person's username and primary email, and the old address lives
on only as a mail alias. One instance moving its sign-in from the Google
button to Okta found seven accounts under addresses the new IdP no longer
knows; five of those people already had a second, newer account under their
new address. The IdP's IT team offered to send notices of every conversion,
which only helps if Agnes has something to do with them.

Agnes keys accounts by email in three ways, and each one breaks here:

1. **Sign-in.** The Google, Microsoft, magic-link and password doors find the
   account with `ensure_user(email)` (`app/auth/provisioning.py`), which
   creates a new account when the address is unknown. A person who signs in
   with their new address gets a second, empty account; their history,
   artifacts, tokens and group memberships stay on the first.
2. **External SSO Sign-in** (the `sso` slot: Entra, Okta, any OIDC provider)
   already stores a Linked identity — `(provider_type, realm, subject)`, where
   the subject is the IdP's stable user id (`oid` for Entra, `sub` for Okta and
   OIDC) — and matches it before email (`bind_external_identity` in
   `app/auth/providers/sso.py`). A renamed person therefore lands on the right
   account, but the account keeps the old email: the design of 2026-08-28
   chose "drift is logged, never rewritten".
3. **Email as a storage key.** Changing `users.email` alone does not work,
   because about seventeen stores use the email, not the user id, as a live
   key: `chat_sessions.user_email` (and the 64 call sites that map a chat back
   to its user with `get_by_email`), `chat_session_participants`,
   `chat_messages.sender_email`, `chat_uploads.owner_email`,
   `chat_upload_conversions`, `user_workdirs` (primary key), `teams_threads`,
   `chat_turns`, `agent_exchange_policies.allowed_emails` (JSON),
   `user_org_attributes` (primary key) and `manager_email`,
   `authoring_suggestions.created_by`, person bindings inside
   `workflow_versions.definition`, `source_connections.config.user_email`,
   and the per-user workdir on disk (`DATA_DIR/users/<slug of email>`,
   `app/chat/workdir.py`) plus `user_local_md/<sha256(email)>.md`. Privilege
   is also granted by address: `access.super_admins` in `instance.yaml` and
   `SEED_ADMIN_EMAIL`. Sessions, PATs and MCP OAuth tokens resolve by user id
   and survive a rename.

What already works and is kept: the Okta and Entra group sources hold the
IdP's user id in `group_sync_state.external_id` after the first link, so
synced groups follow a renamed person; the Google group source looks the
person up by the account's current email on every sync, so it follows a
rename made in Agnes.

## Goals

- When the IdP renames a person who signs in through the External SSO Sign-in,
  the account follows the new email by itself, with nothing lost.
- An admin can change an account's email, and merge a duplicate account into
  the person's original account, completely, from the CLI and the REST API —
  so a conversion notice from IT, or a duplicate that already exists, has a
  fix.
- Vendor-neutral: the same behaviour for Entra, Okta and any OIDC provider
  (Google Workspace can be configured as an OIDC provider in the generic
  preset).

## Decisions

- **(user) Merge is complete.** Everything that references the duplicate
  account moves to the surviving account, not only the things a person uses
  daily.
- **(user) The account follows the IdP's email automatically**, when that is
  safe (rules below); otherwise the sign-in proceeds unchanged and the admin
  is told.
- **(user) Only the External SSO Sign-in stores the IdP's stable id.** The
  deploy-time Google and Microsoft buttons keep matching by email; a
  conversion there is fixed with the admin tools.
- **(my call) Postgres only.** Rename and merge answer `501` on a
  DuckDB-backed instance (`RequiresPostgresBackend`), like every other new
  app-state feature after A3. The SSO slot is Postgres-only already.
- **(my call) No web UI in this change.** REST and CLI only; an action on the
  admin person page (`/admin/users/{user_id}`) is a follow-up. The operators
  who run conversions today use the CLI.
- **(my call) Not exposed as MCP tools.** Both operations change which person
  an account signs in as and who owns what; they get the same
  never-MCP-exposed classification as `POST /api/users/{user_id}/identity-relink`
  and `DELETE /api/admin/sso/identities/{user_id}`, with a reason in
  `tests/test_documentation_api_triple_surface.py`.
- **(my call) The audit trail is never rewritten.** `audit_log` rows of the
  merged account keep its id; the merged account stays in `users`
  (deactivated) so those rows still resolve, and the merge record points to
  the survivor.
- **(my call) One rollout switch**, `account_email_change_and_merge`
  (`purpose="rollout"`, `default=False`, `effect="live"`; `issue` is the
  feature's GitHub issue, or the PR number where there is none, as #7102
  did), gates all three parts. Off: the SSO callback behaves exactly as today, and the two admin
  endpoints answer `404 feature_disabled` (builder: use the codebase's
  existing convention for a switched-off endpoint).

## Part 1 — Change an account's email

One function, used by the admin endpoint, by the SSO sign-in and by merge:
`change_account_email(user_id, new_email, *, actor, source, relink=False,
dry_run=False) -> report`, in a new module (suggested `src/accounts/`).

**Refusals** (each a distinct error code):

- the new address is not a valid email, or equals the current one
  case-insensitively;
- another account holds it (`get_by_email_ci`) → `email_taken`; the message
  names merge as the fix;
- the account is not a person (`kind` is `system` or a service account), or
  is a merged account;
- either the old or the new address is privileged by address — listed in
  `access.super_admins` or equal to `SEED_ADMIN_EMAIL` → `privileged_address`,
  **for every actor (my call)**. Startup recreates a missing seed admin with
  the configured password and Admin membership (`app/main.py`), so renaming
  onto or away from that address hands out or recreates an admin;
  `guard_listed_email` alone is not enough, because it lets a listed actor
  through when super admin mode is off. The fix is to change the list or the
  environment first, which is its own audited act.

**Effect**, in one Postgres transaction under `pg_advisory_xact_lock` on the
user id:

1. Every **live email key** in the reference registry (Part 4) is rewritten
   from the old stored value to the new one (exact match on the stored value;
   the new value is `normalize_email(new_email)`). JSON-held emails
   (`agent_exchange_policies.allowed_emails`, workflow person bindings,
   `source_connections.config.user_email`) are rewritten by named handlers in
   the registry.
   No account holds the new address (that is a refusal), but a row or file
   left by an account that once held it can still sit under it. Such an
   orphan loses to the renamed account **(my call)**: an orphan row in a
   per-user record table (`user_workdirs`) is replaced, an orphan row
   elsewhere stays and is counted, and an orphan directory or file is moved
   aside under `orphaned-<timestamp>`. `user_org_attributes` (and its
   `manager_email`) is not rewritten at all: the org-directory import owns it
   and replaces it on every run, so it is classified import-owned.
2. `users.email` is set.
3. With `relink=True` — "the IdP created a new user for this person" — the
   account's Linked identity, its `group_sync_state` rows and its SharePoint
   membership snapshot are removed, exactly as `identity-relink` does, so the
   next sign-in links the new IdP user instead of being refused with
   `sso_identity_conflict`.

Before the transaction, the person's running chat sessions and sandboxes are
stopped, because a running sandbox has the old workdir path mounted (builder:
reuse what `delete_user(hard=True)` uses, `_stop_before_purge`). After the
commit, the on-disk workdir and `user_local_md` file are moved to the new
email's names (Part 5). Historical **labels** that hold the email (`added_by`,
`resolved_by`, `issue_reports.created_by_email`, `email_at_link`, …) are left
as they were.

The report lists rewritten rows per table and column, file moves, and — when
the account has a Linked identity and `relink` is false — a warning that the
next SSO sign-in sets whatever email the IdP asserts (the IdP is the source of
truth for a linked account; an admin who renames ahead of the IdP is
reverted at the next sign-in, which is intended).

`dry_run=True` runs every refusal check and counts what would change, and
writes nothing.

## Part 2 — The account follows the IdP at sign-in

In `bind_external_identity`, on a subject hit whose asserted email differs
from the account's email case-insensitively, and only with the switch on:

- The asserted email has already passed the domain allowlist and
  `email_verified` in `evaluate_claims`.
- Rename when all hold: no other account holds the address; neither the old
  nor the new address is privileged by address (`access.super_admins`,
  `SEED_ADMIN_EMAIL`) — otherwise whoever administers the IdP could move an
  account onto, or off, a super-admin address; the account is a person. Call
  `change_account_email(..., actor=<the account itself>, source="sso")`.
- **The rename runs after the sign-in response, not inside it (my call).**
  It stops running sessions and rewrites every chat message the person sent,
  which can take seconds; the sign-in must not wait for it or time out at the
  gateway. The callback already hands work to a Starlette `BackgroundTask`
  (`on_identity_bound`); the rename joins it. This sign-in completes under the
  old email, and the account carries the new one moments later. If the
  process dies first, nothing is half-done (one transaction) and the next
  sign-in detects the same drift and tries again.
- Otherwise sign in to the account unchanged (today's behaviour), log a
  WARNING with the user id and the reason code, and write an audit row
  `sso.identity.email_drift` with `{reason, other_user_id?}` — never the
  addresses. `email_taken` is the signal an admin acts on with merge.
- A failed file move never fails the sign-in; it is logged and reported in
  the audit row.
- `preview_binding` (the admin SSO test page) mirrors this: a new outcome
  `rename` ("this sign-in will change the account's email to …") and the
  refusal reason when the rename would be skipped. The docstring's lockstep
  rule applies.
- `docs/auth-sso-okta.md` and `docs/auth-sso-entra.md` replace "drift is
  logged, never rewritten" with the new rule, stating the switch.

The first-sign-in path (no subject hit → email attach) is unchanged.

## Part 3 — Merge a duplicate account into the original

`merge_accounts(survivor_id, merged_id, *, keep_email: "survivor" |
"merged", actor, dry_run=False) -> report`.

The typical call keeps the duplicate's address, because the duplicate was
created under the person's new address: `keep_email="merged"`.

**Refusals:** same account; either account missing; either is not a person
(system, service account) or is already a merged account; the survivor is
deactivated; the actor is the merged account; the protected-account and
listed-address rules of Part 1 for both accounts.

**Effect.** Before the transaction: stop the merged account's running chat
sessions and sandboxes, and revoke its sessions. Then one Postgres
transaction, advisory-locked on both ids:

Let `M` be the merged account's address, `S` the survivor's, `F` the final
one (`S` or `M`), and `T` the tombstone `<merged_id>@merged.invalid`
(`.invalid` is reserved and never routable).

1. Free the address: the merged account's email becomes `T`,
   `active=false`, `deactivated_at`, `deactivated_by=actor`, and its **live
   email keys** move from `M` to `T` (they cannot collide).
2. When `F` is not `S`, rewrite the survivor's live email keys from `S` to
   `F` (Part 1, step 1); `F` is free now.
3. Move every **user-id reference** in the registry (Part 4) from the merged
   id to the survivor id, and every live email key from `T` to `F`, under the
   conflict rule below — so the survivor wins for email keys exactly as for
   ids. Polymorphic references (`resource_grants` and other
   `principal_type`/`principal_id` pairs with a user principal) and user ids
   embedded in strings or JSON move through named handlers.
4. **Links to an outside identity: the most recent one wins (my call).**
   `user_external_identities` (the Linked identity), `group_sync_state` per
   source and `teams_identities` hold at most one row per account. When both
   accounts hold one, the row the person used most recently
   (`last_login_at`, else the link time; builder picks the column per table)
   ends up on the survivor and the other on the merged account — the two rows
   swap. Otherwise the person's next sign-in would hit the deactivated account
   and be refused, and synced groups would follow a stale IdP user. Columns of
   the `users` row that link an outside identity (`slack_user_id` and
   similar; builder lists them) follow the same rule.
5. Set the survivor's `users.email` to `F`.
6. Insert the merge record (Part 6).

**Artifact authorship moves too (my call, follows from a complete merge).**
`docs/artifacts.md` ART-2 says a version's author is the account that
published it, and ART-3 serves viewer data only while that author is
approved. The merged account and the survivor are one person, so the
survivor becomes the author of the merged account's versions, and approval
and review records follow the same rule. This re-attribution happens in one
sanctioned method on `ArtifactsService`, which
`tests/test_artifacts_invariants.py` allows by name, and `docs/artifacts.md`
records it as the one exception to ART-2. Keeping the old author would stop
live viewer data on every artifact the person published from the duplicate.

**Conflicts.** A moved row can collide with a row the survivor already has —
a membership in the same group, a singleton per user such as preferences, a
unique `(owner, name)`. Rule: **the survivor's row wins; the merged
account's colliding row stays on the merged account and is counted.** The
mechanism: each column's bulk `UPDATE` runs inside a savepoint; on an
integrity error (unique, exclusion or check — e.g. a row that would point a
user at themselves) it falls back to row-by-row updates in savepoints, and
the rows that still fail stay. Nothing is deleted. Because the merged account
stays in `users`, every row left on it remains valid.

**Self-check before commit (my call).** Before the transaction counts
references to the merged account per registry column; after the moves it
counts again. For every column, the rows still pointing at the merged account
must equal the rows the report says were kept, and nothing may point at the
tombstone address except what was kept. Any mismatch rolls the whole merge
back with an error naming the column. The dry run runs the same check inside
a transaction it always rolls back, so the preview is the real merge, not an
estimate.

After the commit: move files (Part 5), invalidate in-process caches that hold
memberships, grants or identities (builder: find the existing invalidation
publishers — RBAC, group membership, SharePoint readability), and write the
audit row `user.merge`.

The report — also the whole output of `dry_run` — lists, per table and
column: rows moved, rows kept because of a conflict, and the columns kept by
policy (the audit trail); plus file moves and anything the handlers could not
inspect.

A merge cannot be undone; the dry run is the safeguard, and the CLI prints it
and asks for confirmation unless `--yes`.

## Part 4 — The reference registry, and the guard that keeps it complete

The merge and the rename must know every place an account is referenced, and
the schema grows every week (522 migrations at the time of writing). One
declarative registry is the source of truth, and one test fails when the
schema has a column the registry does not classify.

**Registry** (suggested `src/accounts/references.py`): an entry per
`(table, column)` with

- `kind`: `user_id` | `email` | `principal` (a type/id pair, with the type
  column and the value meaning "user") | `json` / `embedded` (a named handler);
- `policy`: `move` | `keep`, and for `keep` a reason (`audit trail`,
  `historical label`, `not a user reference`).

Foreign keys to `users(id)` are found in the live catalog at run time
(`pg_constraint`), so a new FK column moves without an entry; an entry is
needed only to override (`keep`). Non-FK user references — there are about
250 candidates today: `created_by`, `owner_user_id`, `*_by`, `actor_user_id`,
`principal_*`, `*_email`, … — must each have an entry.

Policy defaults: **ids move** (including attribution columns like
`created_by`, because merged and survivor are one person) except the audit
trail and records whose integrity forbids a rewrite (builder lists them;
`audit_log` at least); **email live keys move**; **email labels stay**.

**Guard** (`tests/db_pg/`, exception 5 — a whole-surface guard): migrate a
Postgres, list every column whose name matches the user-reference patterns
plus every FK to `users`, and fail on each one the registry does not
classify, with a message saying how to classify it. A false positive
(`partition_by`, `email_sent_at`) is classified `keep: not a user reference`.
The same test asserts every registry entry names a column that exists.

JSON columns cannot be found by name. The builder surveys the repositories
for user ids or emails stored inside JSON or composite strings (workflow
definitions, audiences, `user:<id>` resource strings) and gives each a
handler; the dry-run report lists the JSON columns no handler covers as "not
inspected" rather than claiming completeness.

## Part 5 — Files

Per-user files live under names derived from the email and from the id:

- email: `DATA_DIR/users/<slug>/…` (`_safe_email_dir`), `user_local_md/<sha256(email)[:24]>.md`;
- id: `DATA_DIR/user_sessions/<id>`, `DATA_DIR/user_artifacts/<id>`, the
  session export directory `<session data dir>/<id>` (`app/chat/session_export.py`).

Rename moves the email-named entries to the new names. Merge moves the merged
account's entries into the survivor's (for the email-named ones, under the
final address); a name that exists on both sides keeps the survivor's, and
the merged account's copy goes under a `merged-<merged_id>` subfolder.
Session symlinks are absolute and are re-created on the next session spawn.
File moves run after the database commit, are idempotent, and record their
outcome on the merge record (`files_status`); re-running the same merge call
on an already merged pair redoes only the files.

## Part 6 — Data model

One new Postgres-only table (Alembic revision, A3 paved path), `account_merges`:
`merged_user_id` (PK, FK `users`), `survivor_user_id` (FK `users`),
`merged_by`, `merged_at`, `kept_email` (`survivor` | `merged`),
`report` (JSONB), `files_status` (`pending` | `done` | `partial`),
`files_report` (JSONB). No change to `users` or any DuckDB schema.

It lets `GET /api/users/{user_id}` say "merged into …" for a merged account,
lets `POST /api/users/{user_id}/activate` refuse a merged account
(`409 account_merged` — reactivating it would split the person again), and
lets the files phase resume.

## Surfaces

| | Change email | Merge |
|---|---|---|
| REST | `POST /api/users/{user_id}/email` `{email, relink, dry_run}` | `POST /api/users/{user_id}/merge` `{merged_user_id, keep_email, dry_run}` (path = survivor) |
| Authorization | `require_super_admin` (admin when super admin mode is off), as `identity-relink` | same |
| Audit | `user.email_change` (catalog, mutation; params: user id, source, counts, `relink`) | `user.merge` (survivor, merged, `kept_email`, counts) |
| CLI | `agnes admin change-email <user> <new-email> [--relink] [--dry-run]` | `agnes admin merge-accounts <duplicate> --into <original> [--keep-email merged\|survivor] [--dry-run] [--yes]` |
| MCP | exempt, with reason | exempt, with reason |

`<user>` accepts an id or an email, like the existing admin user commands.
Also: `docs/api-reference.md`, the endpoint smoke in
`tests/db_pg/test_endpoints_smoke.py` (both backends; DuckDB answers 501),
`make update-openapi-snapshot`, a changelog fragment, `GLOSSARY.md` entries
for **Account merge** and **Merged account**, a section in
`app/user_docs/admin-guide.md` ("When a person's email changes"), and the SSO
docs above. New audit action `sso.identity.email_drift` goes in the catalog.

## Operator runbook (goes into the admin guide, vendor-neutral)

Before moving an instance to a new IdP, ask the IdP's IT for the people whose
address changed. For each:

- no account under the new address yet → `agnes admin change-email <old> <new>`
  before their first sign-in, so the first SSO sign-in attaches to the
  original account;
- an account under the new address already exists →
  `agnes admin merge-accounts <new> --into <old> --keep-email merged --dry-run`,
  read the report, run it without `--dry-run`.

After the move, conversions where the IdP renames the person need nothing.
Where the IdP creates a new user instead, IT's notice is acted on with
`change-email --relink`.

## Non-goals

- Stable-id matching for the deploy-time Google and Microsoft buttons
  **(user)**.
- A web UI **(my call, follow-up)**.
- Detecting candidate duplicates automatically; the `email_drift` audit rows
  and IT's notices are the inputs.
- Undoing a merge.
- DuckDB-backed instances.
- SCIM provisioning, where the IdP pushes renames and removals to Agnes
  without a sign-in. Deferred in the group-sources design of 2026-10-03
  (Google does not offer it, and it needs inbound connectivity from the IdP).
  When it comes, a SCIM rename calls `change_account_email`.

## Which IdPs follow by themselves

Every IdP behind the External SSO Sign-in follows a rename by itself when it
keeps the person's subject: Entra (`oid` does not change with the UPN or
mail), Okta (`sub` is the Okta user id), Google Workspace configured as an
OIDC provider (`sub` survives a primary-email change). An IdP that creates a
new user for the person, or that is configured to send the email as `sub`
(possible with some Keycloak mappers or ADFS claim rules), looks like a new
person; the admin tools handle it. The deploy-time Google and Microsoft
buttons, magic link, password, the Keboola door, the Keboola header and the
MCP edge identity keep matching by email, so after an admin rename they reach
the account under the new address. Row-level policies of type
`eq_caller_email` compare the account's current email, so after a rename the
person sees rows carrying the new address and stops seeing rows carrying the
old one.

## Anti-goals

- An IdP administrator gains a privileged Agnes account by renaming someone.
- Rows disappear silently: every row not moved is counted in the report,
  nothing is deleted.
- A half-merged account: the database part is one transaction; only the file
  moves can be partial, and they are recorded and resumable.

## Testing (rule 13)

Basic coverage per feature, through the API on Postgres: change-email main
case (chats, uploads and the workdir follow), `email_taken` refusal, the
listed-address boundary; merge main case with a conflicting membership and a
moved PAT that still authenticates; SSO follow at sign-in plus the
listed-address refusal (a security property, exception 2); merge atomicity on
a forced failure (exception 3); the registry guard (exception 5).

Beyond the tests:

- a live run against a local Postgres: two accounts filled with data across
  the surfaces (chats and uploads, artifacts, PATs, groups and grants,
  agents, workflows), dry run, merge, then every surface checked through the
  API and CLI as the survivor — chats listed, the duplicate's PAT
  authenticating, artifacts owned, group access, files on disk;
- a rehearsal on a copy of a real instance's database restored into a
  throwaway Postgres inside that instance's own infrastructure, never on a
  laptop: dry run and merge of the known duplicates, reports reviewed;
- SSO follow-at-sign-in against real IdPs: an Entra test tenant, an Okta
  org, and Google Workspace as OIDC, each by renaming a test user and signing
  in;
- rollout: the switch on the internal dev instance first, then the
  customer's dev instance, then production, with every merge run as a dry
  run first.

## Left to the builder

The exact registry classification of each column; the list of `users`
columns that carry an outside identity; JSON/embedded handlers; which caches
to invalidate; error-code names; CLI argument resolution; how the switch-off
answer looks; whether the merge needs a raised `statement_timeout`.

## As built

Where the build deviated from this design:

- A rename or merge stops running conversations with its own canceller and
  kill reason, not the account delete's. A rename fences only the person's
  own conversations; a merge fences every run of the merged account and also
  stops the survivor's sessions when the survivor's address changes.
- The `user.merge` audit row is written right after the database part
  commits (or after the dry run's rollback, or before a replay's files
  step), so a files step that then fails cannot leave a merge unaudited; the
  files outcome lives in `account_merges.files_status` and the report. A
  files step that fails after the commit, including failing to record its
  outcome, ends `partial` with a short `error:<type>` outcome (key `files` or
  `merge_record`) and the request answers 200; repeating the merge finishes
  it.
- The SSO follow trusts the identity provider: a linked identity that starts
  asserting an address no account holds (from an allowed domain) takes it,
  and the real owner of that address is later refused with
  `sso_identity_conflict` at first sign-in; the admin corrects the address
  at the identity provider and renames the account back (unlinking would let
  the owner's next sign-in attach to it by email). Renaming back moves every
  row keyed to the contested address, including any created meanwhile.
- A merge revokes the merged account's web sessions inside its transaction,
  where it sets the session floor. Before it does, it revokes the merged
  account's live MCP OAuth access tokens issued before its previous floor (a
  sign-out, a password change or reset, an admin revoking its sessions), so
  the merge does not bring back a token those had ended; the report and the
  audit row count them (`oauth_tokens_revoked`). Refresh tokens are left
  alone, as revoking sessions leaves them.
- A merge never brings back what an admin ended. When the merged account
  was already deactivated before the merge (which revokes nothing and relies
  on `active`), the merge, before the rows move, revokes all its live
  credentials (personal access and agent tokens, MCP OAuth access and
  refresh tokens, unused MCP authorization codes and setup tokens), locks an
  unlocked phone PIN and expires its pending phone enrolments; the report
  counts these per table (`deactivated_credentials_revoked`). Its phone
  numbers are released (user decision, a deliberate exception to "nothing is
  deleted"): inside the merge transaction, before the rows move, the merge
  deletes its `user_phone_numbers` rows, the link from each number to the
  account, and counts them in `phone_numbers_released` (the audit row holds
  the count only; the report never lists the numbers, as no admin surface
  shows another person's numbers). A number cannot move:
  `user_phone_numbers` has no verification state the caller-ID lookup
  checks, so caller ID would authenticate as the survivor unverified.
  Released, the number has no owner, so the person can enrol and verify it
  again on the survivor. The generic move then finds no row for the
  merged id and the self-check expects none, so the deleted rows count as
  neither moved nor kept. Its PIN (locked) and enrolments (expired) stay on
  the deactivated account (excluded from the move and listed in
  `kept_by_policy`). A dry run reports the count and deletes nothing (its
  transaction rolls back). Its agents, except its
  default agent and managed workflow copies (those run only through their
  paused workflow), are paused through `AgentPausesPgRepository.pause_on`;
  `agents_paused` counts the paused agents that moved. Its default agent
  cannot be paused, so its enabled schedules and inbound triggers are
  switched off through their writers (`default_agent_disabled`); it moves
  only when the survivor has no default agent, otherwise (the usual case,
  the slugs collide) it stays on the deactivated account. Its group
  memberships and direct rights (`artifact_user_grants` with their
  `artifact_access_ends`,
  `chat_channel_artifact_grants`, user-principal `data_app_collaborators`,
  `chat_channel_members`, `chat_channel_invitations`,
  `chat_session_participants` (both columns, in sessions it does not own;
  its rows in the sessions of its own that actually moved go with them, and
  where the survivor already takes part its row is reopened and the
  duplicate's is marked left), a pending `artifact_ownership_transfers`
  offer to or from it (deactivation through `PATCH /api/users/{id}` or
  `POST /api/users/{id}/deactivate` already cancels these with reason
  `deactivated`; one still pending, on an
  account deactivated before that or by a path that bypasses it, is
  cancelled with reason `account_merged` through
  `cancel_pending_for_user_in`, `to_user_id` and `from_user_id` kept, and
  after the commit settled through `ownership_offers.settle_closed`, which
  resolves its notices and audits `artifact.ownership.offer_close`),
  `workflow_approvals` and `workflow_human_tasks` assignees,
  `workflow_deputies`,
  `issue_participants`, user-principal `spending_mandate_spenders`,
  `spending_mandates.funding_user_id`, `wallet_allowances`, `metric_owners`,
  ownership of owned groups, `user_groups.owner_id`, listed as
  `owned group <name> (<id>)`),
  the rights named by its address (other owners' `agent_exchange_policies`
  allow-lists, person bindings and consents in workflows it does not own,
  source connection owners: the address step stops at the tombstone instead
  of moving on to the final address; bindings in its own workflows, which
  move paused, follow to the final address) and its own credentials to
  outside systems
  (`source_user_credentials`, `source_oauth_flows`, `mcp_user_oauth_tokens`,
  `mcp_user_secrets`, `mcp_oauth_flows`) stay on the deactivated account
  (excluded from the move, listed in `kept_by_policy`) and are listed by type
  and id, never by value, in `access_kept`, groups as `group <name> (<id>)`,
  so a deactivated duplicate's dormant rights, Admin included, do not pass
  to the survivor. A group synced from the identity provider can still be
  added back by the survivor's next sign-in. For an active duplicate they
  move as before, and `groups_brought`, keyed by group id, lists the groups
  the survivor gains with their name, marking Admin, Super admin and groups
  that grant transcript or audit log access; `owned_groups_brought`
  (group id to name) lists the owned groups whose ownership moves to the
  survivor. `user_groups.owner_id` is registered as a move;
  `user_groups.created_by` holds the creator's address (or, for an owned
  group created by an actor without one, the owner's id), so only an id
  value moves and an address stays as a label. Its
  workflows move paused with reason `ownership_transfer`, as a hand-over
  pauses them (`workflows_paused`). Hosted data-app jobs have no pause, so
  they are not paused. With an active duplicate all of these, its phone
  numbers included, move as before.
  Links to outside identities (SSO, Slack, Telegram, Teams) move to the
  survivor in both cases, by design.
- A personal access token, an agent token of an agent that moved, and an MCP
  OAuth access token of a merged account, including the chat-session token
  the kai bridge caches, resolve to the survivor under one narrow resolver
  rule: a recorded merge, and the token's own row as currently stored names
  that exact survivor (for an agent token, its agent too). The rule checks
  the recorded merge and the credential's current stored ownership; it does
  not prove that the merge moved the credential, so a row reassigned by any
  other writer resolves the same way. The chat user-memory tools
  accept such a token as the survivor. Browser sessions and the chat-sandbox
  and agent-session tokens of the merged account stay refused: an
  agent-session, co-session or channel-session token whose `iat` is earlier
  than the latest merge into any account it names is refused (the token
  carries only the session id, so the survivor's own pre-merge tokens are
  refused too; the next turn mints a new one).
- The SSO follow refuses an asserted address that any by-address reference
  already names (`address_has_references`, checked inside the mutation
  transaction before anything is rewritten); the admin path keeps adopting
  such rows after its dry run.
- A rename records its file move in `account_email_changes` (`pending`, then
  `done` or `partial`). A repeated `change-email` with the same address, the
  same API call, or the person's next SSO sign-in finishes an unfinished
  move; `same_email` is answered only when none is pending.
- Part 3's order changed: the survivor's `users.email` becomes `F` right
  after step 2, before the id moves, so the email-key moves of step 3 know
  who owns `F`.
- A row that cannot move is counted by why: `kept_conflict` for a unique or
  exclusion violation, `kept_invalid` for a check, foreign-key or not-null
  failure. After a failed bulk update the fallback bisects the rows in
  savepoints instead of going row by row.
- Repeating a merge (a replay) targets the current survivor and returns only
  what it moved itself (the files step); the row counts are the original
  merge's. Chained merges re-point records: merging B into C moves the
  record of A (merged into B before) to C, so repeating A into B is refused
  with `409 account_merged` naming C, and repeating A into C finishes A's
  files under C's address with every former survivor's address along the
  chain treated as the merged side.
- A time limit on a per-user artifact share (`artifact_access_ends` with
  `target_kind = 'user'`) moves with the share: on an active merge it follows
  the duplicate's grant to the survivor unless the survivor already holds a
  grant on that artifact, in which case the survivor's share keeps its own
  end and the duplicate's end stays. An end the survivor holds without a
  grant (a stray end) is replaced by the duplicate's.
- A notification addressed to the account (`target_type = 'user'`) moves its
  target and rewrites the matching `:`-separated segment of its `event_key`;
  when the survivor already has the same notice, the duplicate's is resolved
  instead, so no two identical open notices remain.
- Client identities of kind `email` (`client_identities.value`) are a live
  email key, rewritten by a handler, so a renamed or merged account still
  matches its clients' sessions.
- `store_submissions.submitter_id` moves. The name pattern now also covers
  person-like id columns (`submitter_id`, `requester_id`, `reviewer_id`,
  `assignee_id`, `member_id`, `recipient_id`, `sender_id`, `invitee_id` and
  similar), and the pair guard also catches a plain `kind`/`type` column next
  to a `value` column.
- The registry guard also requires every polymorphic id column (`<x>_id` or
  `<x>_ref` next to `<x>_kind` or `<x>_type`) to be classified, because the
  name patterns cannot tell such a column names an account. A user-kind
  pair is a principal ref (`notifications.target_id` for `target_type =
  'user'`) or a handler (`artifact_access_ends.target_id`); the others are
  classified as not a user reference.
- `chat_session_participants` rows move as whole rows: the address handler
  moves `user_email` and, when an account already holds the new address,
  sets `user_id` to that account; an id handler moves `user_id`. A merged
  account's row in a conversation the survivor already takes part in stays,
  is counted, and is marked left; when the survivor's own row there had left
  while the merged account's was live, the survivor's row is reopened. A
  raced unique conflict in the address handler is retried once. The
  self-check counts both columns.
- A rename refuses a malformed new address with `422 invalid_email`
  (whitespace or control characters, not exactly one `@`, an empty local
  part, a domain without a dot, more than 320 characters) and refuses with
  `409 workdir_collision` when another account's address maps to the same
  chat workspace folder.
- The identity swap keeps the most recently used identity, falling back to
  link time.
- `chat_sessions.shared_reads` lists are unioned on a merge.
- `invalid_email` is a fourth reason of the `sso.identity.email_drift` audit
  row, besides `email_taken`, `privileged_address` and `not_a_person`.
- The workflow person-binding rewrite keeps the workflow's digest, so its
  owner must save it again.
- `telegram_links` is an identity table.
- The SSO follow checks the guards again before it stops anything. The
  background rename reads the switch before stopping the person's
  conversations and again right before the rename. A refusal found only in
  the background, including losing the address to a concurrent change, writes
  the same `sso.identity.email_drift` row.
- `main` later removed shared conversations and agent messaging
  (`0640_drop_co_sessions`, `0686_drop_agent_messaging`), so
  `chat_session_participants`, `agent_exchanges`, `agent_channels`,
  `agent_handoffs`, `agent_handoff_permissions` and `agent_thread_watches`,
  named above, no longer exist and the merge no longer handles them.
