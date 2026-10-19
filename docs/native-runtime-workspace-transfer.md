# Preparing existing Kai workspaces for native chat

The native runtime never calls Kai to recover an old conversation. Before changing
`chat.provider` from `kai-agent` to `docker`, export every existing Kai workspace
that must remain usable. A missing or stale prepared snapshot blocks that chat's
handoff; it does not silently continue with an empty workspace.

This is currently an operator-assisted migration. Kai's file-browser API filters
hidden/internal entries and refuses some downloads. Two identical browser listings
do **not** prove that a sandbox was fully exported. This release cannot automate a
complete export through that API alone. If the sandbox provider offers no complete
filesystem export, leave the instance on Kai until that export capability exists.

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
