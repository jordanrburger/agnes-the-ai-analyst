# Preparing existing Kai workspaces for native chat

The native runtime never calls Kai to recover an old conversation. A missing or
stale prepared snapshot blocks that chat's handoff; it does not silently continue
with an empty workspace. Prepare all workspaces before switching if every old
chat must be immediately available. On Postgres, operators can instead stage old
workspaces in the background after switching, while new native chats run.

This is currently an operator-assisted migration. Kai's file-browser API filters
hidden/internal entries and refuses some downloads. Two identical browser listings
do **not** prove that a sandbox was fully exported. This release cannot automate a
complete export through that API alone. If an available sandbox provider offers no complete
filesystem export, leave the instance on Kai until that export capability exists.
An already missing source has the separate, explicitly approved procedure below.

## Preparation

1. Keep the instance configured for `kai-agent`. Stop admission from every chat
   producer (web, Slack, schedules and agent API), finish or stop running turns,
   and stop gateway workers and any process writing inside source sandboxes.
   Keep the source sandboxes and their storage intact. A paused gateway does not
   itself prove that a background sandbox process stopped.
2. In the instance's application environment, using its usual database and data
   volume configuration, run:

   ```sh
   python scripts/ops/prepare_chat_runtime.py --inventory
   ```

   The result maps Agnes conversation IDs to current Kai engine IDs. It includes
   archived and profiled conversations, because these can be opened again.
3. Through the sandbox provider's authenticated administrative export facility,
   obtain a complete tar archive of each stopped workspace. The archive must
   start at the workspace root (for example `outputs/report.csv`); an optional
   `./` prefix is accepted. Include hidden user files. The exact export command
   depends on the sandbox provider and is deliberately not invented here.
   Do not substitute the Files panel ZIP or a recursively fetched browser list.
4. Import each archive while its conversation is still quiescent:

   ```sh
   python scripts/ops/prepare_chat_runtime.py \
     --chat-id '<Agnes conversation ID>' \
     --archive '/secure/export/workspace.tar' \
     --source-quiesced
   ```

   The explicit confirmation is necessary: the CLI can reject an observed live
   gateway lease, but a separate process cannot inspect in-memory coordination
   state or prove that all external writers stopped. On DuckDB, stopping the
   application also releases its exclusive database lock.
5. Check that every required import succeeded, then change the instance provider
   and restart the deployment using the normal deployment procedure. Do not admit
   new Kai turns between export and cutover. Editing or removing exported history,
   or appending an assistant/tool response, makes the snapshot stale. Newly queued
   user messages may be appended before the native gateway attaches; they do not
   invalidate the unchanged exported prefix. Changes to files alone cannot be
   detected after Kai is disconnected.

## Managed host cutover with background migration

The managed host tools keep the original offline behavior unless the operator
creates the native descriptor with `configure_runtime.py descriptor --mode native
--background` and the usual explicit release, capacity and host arguments. This
records `workspace_migration: background` in the capture-bound descriptor. It is
only valid when switching from Kai to native; a Kai rollback descriptor cannot
use it. Omitting the option still requires all workspace imports before switching.

For this mode, follow the normal rehearsal, runtime-overlay configuration and
maintenance-window procedure, with these differences:

1. The rehearsal report must also contain passing `background_import` evidence
   for the pinned release. The existing history/file handoffs, reboot, Docker
   recovery, concurrency and shared-host budget checks remain required.
2. During the agreed maintenance window, `maintenance.py prepare` stops writers,
   verifies database restores and captures the Kai conversation IDs, engine
   generations and history hashes. The pending inventory is sealed in the
   maintenance capture and bound to its descriptor. Keep the normal data snapshot
   and source-retention steps; this inventory is not a file backup.
3. Run the usual `proof` and `switch` steps without the offline `import` step.
   They require verified runtime settings, verified database backups, stopped
   writers and the captured pending inventory. Their result records
   `background_migration_ready: true`, `migration_verified: false` and the number
   of pending conversations. A changed or missing inventory refuses the switch.
4. After native startup, run the per-conversation background imports below. New
   chats are available immediately; each old chat remains unavailable until its
   verified snapshot is prepared. Retain the capture inventory for reconciliation
   with the current background inventory and the completed imports. The initial
   pending count is an audit record, not a live progress counter.

The separate resize/reboot still needs its own agreed outage. Create the final
maintenance capture after any resize: a capture cannot be reused across boots.
Background mode does not make the host transition itself outage-free and does
not permit overwriting an already native workspace or deleting the Kai sources.

## Background imports after the provider switch

This is an operator-run host migration tool, not an application feature or an
automatically scheduled job. It runs only when explicitly invoked with
`--background` and a supplied archive and source-quiescence attestation. Internal
tooling is exempt from rollout switches under `CONTRIBUTING.md`; no additional
instance switch is required.

This mode requires Postgres and `chat.provider: docker`. It does not require an
application outage. Source Kai turns must have drained and all writers inside
each exported source sandbox must have stopped; keep the sources and recovery
archives intact. Do not restart Kai chat admission while exporting. A snapshot
clone made before the last source write is only a rehearsal, not a migration.

After the normal provider deployment, new chats run natively. Existing chats
without a verified snapshot cannot continue yet. Their messages, uploads and
artifacts remain in their existing stores. This is temporary unavailability of
unprepared conversations, not uninterrupted service for every old chat.

Inventory and import one conversation at a time from the instance's application
environment, using its normal Postgres connection and shared data volume:

```sh
python scripts/ops/prepare_chat_runtime.py --background --inventory
python scripts/ops/prepare_chat_runtime.py --background \
  --chat-id '<Agnes conversation ID>' \
  --archive '/secure/export/workspace.tar' \
  --source-quiesced
```

The inventory includes a `prepared` flag. Resume a batch by skipping prepared
conversations; ones that already entered native disappear from the migration
inventory. A live gateway owner makes that conversation's import refuse: defer
it and retry once the owner releases it. Process other conversations meanwhile.

Background import writes a verified immutable snapshot only. It never replaces
an active workspace. The native gateway installs the snapshot when that chat
next starts. Publication is atomic and first-writer-only: a concurrent import,
a retry or a different archive cannot replace a prepared snapshot. An already
native conversation and a new native chat are refused. The native runtime makes
no Kai requests to perform the restoration.

Queued user messages after export remain supported. Any assistant/tool answer
or modification of the captured history invalidates the snapshot. An invalid
prepared snapshot needs operator investigation and a fresh quiescent capture;
background retry deliberately does not overwrite it. The original stopped
bulk-import procedure remains available, but must not be used to import into a
running native instance because it installs files immediately.

## Batch background migration from a local Kai sandbox gateway

Where Kai sandboxes run as local Docker containers under apps-runner's Kai
sandbox gateway, `scripts/ops/native_runtime/kai_background_migration.py`
drives the background import above for a whole instance. It changes nothing
about the importer's checks; each conversation still goes through
`prepare_chat_runtime.py --background`. It does not stop the instance, back up
databases or change the host's upgrade mode: backups and pausing releases stay
with the deployment's own procedure.

Like the per-conversation background import, it needs Postgres app-state (a
Compose container or an external managed database; the tool reads it only
through the application) and `chat.provider` already switched to `docker`.
In addition it applies only when the following hold; otherwise import
conversation by conversation as above:

- the Kai engine's database is a local Postgres container whose `chat` table
  maps `sandbox_id` to the engine chat;
- Kai sandboxes are local Docker containers created by apps-runner's Kai
  sandbox gateway (labelled `agnes.kai-sandbox`), and that gateway is the
  only one on the Docker daemon; the tool refuses sandboxes of several
  gateways. Sandboxes hosted by a remote provider cannot be exported this
  way.

Every command takes `--root`, an absolute directory on the shared data volume
at the same path on the host and in the container. `export` creates it owned
by root and readable by the application's group; it refuses an existing
directory owned by anyone else. The archives, `sources.json` and the empty
archive stay root-owned and read-only for the application; the captured
sandbox state in `raw` is readable by root only. Only `state/`, which holds
the plan and `results.jsonl`, is writable by the application user.

### Before upgrading past the Kai sandbox gateway

Releases from the one that removed the `kai-agent` provider on no longer ship
the Kai sandbox gateway, so nothing pauses or stops a Kai sandbox any more,
and the native Docker reaper only looks at its own sandboxes (a different
label). A Kai sandbox left running or paused stays that way, and `export`
refuses while one does. The workspace of each sandbox lives in its stopped
container, so the containers must be stopped, never removed, until the import
is done. On a host with local Kai sandboxes, before or right after the
upgrade:

1. Drain the writers. Switch `chat.provider` to `docker` and restart, so no
   new turn reaches a Kai sandbox, and stop the Kai engine container
   (`docker stop <kai-agent container>`), so nothing resumes one.
2. Stop every Kai sandbox, unpausing the paused ones first:

   ```bash
   docker ps -q --filter label=agnes.kai-sandbox=1 --filter status=paused | xargs -r docker unpause
   docker ps -q --filter label=agnes.kai-sandbox=1 | xargs -r docker stop
   ```

3. Confirm that none is left running or paused: `docker ps -q --filter
   label=agnes.kai-sandbox=1` prints nothing, and `docker ps -a --filter
   label=agnes.kai-sandbox=1 --format '{{.Names}} {{.Status}}'` lists each
   as `Exited`.
4. Run the batch migration below (`export`, `plan`, `approve`, `check`,
   `migrate`).
5. Only once `migrate` has prepared every conversation and
   `prepare_chat_runtime.py --background --inventory` lists none as
   unprepared, remove the containers:
   `docker ps -aq --filter label=agnes.kai-sandbox=1 | xargs -r docker rm`.
   Keep the `--root` directory, which holds the archives, as the record of
   the import.

After the provider switch, once every Kai sandbox is stopped as above:

1. On the host, as root, with the script copied out of the application image:
   `export --root <dir> --app-container <api or gateway container>
   --kai-db-container <Kai Postgres container>`. It refuses unless every Kai
   sandbox (warm spares excluded) is Exited and maps to a Kai engine chat in
   the Kai database. It archives the sandbox of every conversation in the
   background inventory, skips (and lists) one whose conversation is no longer
   pending, such as one already continued on native chat, and archives
   `/home/kai/workspace` of each (a missing or non-directory root is blocked), and
   writes `sources.json` with a new capture ID. A sandbox it cannot copy is
   recorded as blocked and is never imported empty. Two conversations that
   share one Kai engine chat are refused. A rerun sets the previous
   `sources.json` aside; a plan from an earlier capture is refused.
2. In the application container: `plan --root <dir> --days <N>` lists every
   pending conversation with a message in the last N days whose sandbox was
   neither archived nor blocked in the capture, with per-conversation evidence (no sandbox in the capture, number of user
   entries in its host workspace). A conversation with host user files needs a
   real archive of that directory (`workspace_export.py`, then a single
   background import); rerun `plan` afterwards.
3. `approve --root <dir> --accepted-by <operator> --reference <decision>`
   accepts the empty workspaces. It refuses a plan with unverified
   conversations or host user files, rechecks every listed host workspace, and
   records the capture and a digest of the entries; a plan edited afterwards
   is refused. The digest detects edits; it does not authenticate the operator.
4. `migrate --root <dir> --days <N> [--sample] [--workers 1-8]` imports newest
   first: a conversation with an archive from it, an accepted one with an empty
   workspace after rechecking its host directory just before its own import,
   and nothing else. The importer checks, just before it imports, that the
   conversation is still in the Kai engine period that was captured or
   accepted. Nothing changes that period for a conversation awaiting import
   while this procedure runs: Kai no longer serves it and native chat refuses
   it. If the result log cannot be written, queued imports are cancelled and
   the conversations without a record are listed. An interruption (Ctrl-C;
   run `docker exec` with `-it` so it reaches the tool) cancels queued
   imports, lets the running ones finish, records them and stops; rerun to
   continue. One run at a time holds the result log. Imports have no deadline
   and run in their own process session, so only Ctrl-C drains them: after
   killing the tool any other way, wait for or stop the remaining
   `prepare_chat_runtime.py` processes in the container and reconcile the
   background inventory with `state/results.jsonl` before rerunning. Each
   result, including the acceptance, is appended to `state/results.jsonl`.
   `--sample` imports one of each kind. A rerun skips prepared conversations.
5. On the host, as root, `check --root <dir>` before and after each `migrate`
   refuses if any Kai sandbox changed since the capture.

Completion is the background inventory listing no unprepared conversation in
scope, not the summary line.

## Data contract and recovery

Imports reject traversal paths, duplicate entries, user symlinks/hardlinks,
non-regular files, truncated archives and transfers exceeding 10,000 files or
100 MiB of uncompressed file data. The importer never extracts tar members through
filesystem links. If a workspace exceeds these limits or contains unsupported
user entries, leave that chat on Kai and arrange a complete supported transfer.

Agnes regenerates managed workspace roots (`.claude`, `CLAUDE.md`,
`CLAUDE.local.md`, `snapshots`, `scripts`, `scaffolds`, `uploads` and `.agnes`); these are excluded from automatic restoration into the active user workspace. The
complete source archive and its managed files remain in the private recovery
store, including custom skills and modifications to managed scripts. Canonical
uploads, conversation messages and artifact objects stay in their existing
stores. Changes made inside managed roots are preserved for recovery but are not active
after the switch; promote custom skills through the supported skill mechanism or
move scripts into ordinary workspace paths before exporting. This is a functional
migration limitation, not a claim of automatic feature parity.

Snapshots under `DATA_DIR/chat_runtime/<chat-id>/` contain checksummed immutable
file generations and a manifest tied to the exported transcript prefix and its
last message cursor. The manifest also records the current Kai engine generation;
a snapshot from an earlier runtime period is rejected even if the text matches.
The exported prefix must remain unchanged, and only queued user messages may
follow it. Older snapshots without a history cursor retain strict full-transcript
validation. Empty
directories and ordinary file/directory permission bits are restored, as are
user Git repositories under the workspace root or nested directories.
Restoration replaces the user workspace, so a file deleted in the source does
not reappear from an older host copy. Previous host entries are moved to a
`previous-*` recovery directory under that same per-chat directory before the
replacement. An installation error rolls these moves back. Keep these private
recovery directories until the migration has been verified and the normal
backup retention process permits removal. The importer does not delete source
sandboxes, database rows, uploads or artifact objects.

Every later Kai-to-native switch requires a fresh complete export. Never reuse
an archive from an earlier runtime period. A successful import checks the bytes
in the supplied archive; it cannot prove an operator selected the correct source
sandbox or captured every file. Fully automatic, zero-loss switching remains
blocked on a complete source export protocol with source-side quiescence.

## An already missing source

A confirmed missing source is different from an export failure, timeout or
permission error. The stopped-instance bulk migration can accept the former
only through a per-conversation operator decision. It still imports a verified
archive of retained local files and verifies unchanged conversation history;
it does not treat absent files as successfully recovered.

1. Verify that the original sandbox is missing, inspect provider snapshots and
   alternate backups, and retain the evidence. Obtain explicit acceptance of the
   unavailable original files for this conversation. Do not infer acceptance for
   other conversations or for future runtime generations.
2. Under the normal stopped-writer capture, preserve all files that remain in the
   conversation's host workspace and independently retain its backup. Use the
   shipped `workspace_export.py` to export that actual directory, including
   hidden user files, to `<exports>/<chat-id>/`. If no local workspace exists,
   record that fact in the absence evidence before exporting an empty staging
   directory. Never replace an existing workspace with an empty directory.
   Existing upload/artifact stores and older recovery generations are retained.
3. Write the normal `source.json` with the captured `chat_id`, `engine_chat_id`,
   `history_sha256`, and `recovery_reference` for the retained local backup.
   Add `"source_kind": "retained_local"`. Its `source_quiesced: true` refers to
   the actual local directory exported, not the missing remote sandbox.
4. Separately prepare an operator-controlled JSON list of acceptances. Each
   entry contains the exact `instance`, `capture_id`, `chat_id`,
   `engine_chat_id` and `history_sha256` from this capture, plus:

   ```json
   {
     "accepted": true,
     "accepted_by": "operator@example.com",
     "acceptance_reference": "retained-operator-decision",
     "evidence_reference": "retained-source-and-backup-absence-evidence",
     "reason": "source_not_found"
   }
   ```

   These are the additional fields, not a complete entry. References identify
   retained evidence, never credentials. The tool validates scope and required
   attestations; it cannot authenticate a human decision or independently query
   every provider's backups. Keep this file and the sealed index in the trusted,
   operator-owned capture, outside sandbox-writable storage.
5. Seal the captured inventory with `assemble_exports.py` using the usual
   `--instance`, `--capture-id`, `--inventory` and `--exports` arguments, plus
   `--unavailable-sources <operator-acceptances.json>`. Unlisted conversations
   still require their full original exports. Duplicate, stale, unknown or
   differently scoped approvals are refused. Archive checksums, quiescence,
   retained backup references and archive safety checks remain mandatory.

Such an index uses format 2 so an older importer refuses it rather than ignoring
its acceptance fields. Ordinary complete exports retain format 1. Bulk import
uses the same history-preserving archive importer for both kinds, records each
acceptance in its journal, and returns `accepted_unavailable_sources` separately
from completion. Completion means every candidate was handled under its recorded
policy, not that missing original files were recovered. A later provider switch
requires fresh capture-bound evidence; this does not enable automatic fallback
when a live sandbox becomes unavailable.
