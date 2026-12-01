# Prepared Kai workspaces on native chat

The `kai-agent` chat provider is removed, and every instance that ran chat on it
now runs on the `docker` provider. A conversation that started on Kai keeps its
Agnes chat ID, messages, uploads and artifacts. Its files continue only from a
prepared workspace snapshot: the native gateway installs the snapshot when that
chat is next opened. The native runtime never calls Kai to recover a
conversation, so a chat without a verified snapshot stays read-only
(`session_awaiting_import`), and a stale or invalid one keeps
`session_runtime_unavailable` with the reason in the app log.

The handoff code that installs those snapshots (`app/chat/runtime_handoff.py`,
`app/chat/runtime_workspace.py`) stays until no prepared snapshot is left
uninstalled on any instance. The batch migration tooling for the cutover itself
(`scripts/ops/native_runtime/`, the managed-host reconcile script) is removed:
every instance has been cut over.

## Checking what is left

In the instance's application environment, using its normal Postgres
connection and shared data volume, run:

```sh
python scripts/ops/prepare_chat_runtime.py --background --inventory
```

It lists the Kai conversations that have not entered native chat yet. Each has
a `prepared` flag: `true` means a verified snapshot is waiting to be installed
on the chat's next start, `false` means none was imported and the chat stays
read-only. A conversation that already entered native chat disappears from the
list. No entry with `prepared: true` on any instance is the condition for
removing the handoff code.

## Installing every prepared snapshot

A snapshot is otherwise installed only when someone opens its chat again, so a
chat nobody reopens keeps its snapshot waiting. To install all of them at once,
while the instance serves chats, run in the same environment:

```sh
python scripts/ops/prepare_chat_runtime.py --background --install-prepared --dry-run
python scripts/ops/prepare_chat_runtime.py --background --install-prepared
```

For each prepared conversation, the command does what the chat start does,
without starting a sandbox: it restores the snapshot into the chat's work
directory, records the restore, clears the Kai sandbox reference and switches
the conversation to native chat. The next start of that chat seeds the history
as usual. `--dry-run` verifies every snapshot and changes nothing. Both print
a JSON summary: how many conversations were installed (or would be), how many
files and bytes were restored, the conversations skipped and those that
failed, each with a reason.

The command takes the conversation's chat ownership for the time of the
install and keeps renewing it, so a chat that is open right now is skipped with
`live gateway owner`; run the command again later for those. It refuses to
install unless the `chat_durable_turns` switch is on, because only with it does
the chat start honor that ownership. A conversation whose ownership is lost
during the install is reported as failed and is not switched. A failed conversation keeps its
snapshot and workspace unchanged: a snapshot whose conversation changed after
the export stays prepared and needs an operator, as on a normal chat start.
The exit status is 1 when any conversation failed. The command is safe to
repeat: an installed conversation is native and is not selected again.
Restoring needs disk space for the restored files next to the snapshot. The
`bytes` of the dry run is their content size; many small files take more space
on disk than that, so keep a margin.

## Importing a retained archive

A conversation that is listed as unprepared stays read-only unless an operator
still holds a complete archive of its Kai workspace from the cutover. Such an
archive can be imported while the instance serves chats:

```sh
python scripts/ops/prepare_chat_runtime.py --background \
  --chat-id '<Agnes conversation ID>' \
  --archive '/secure/export/workspace.tar' \
  --expected-engine-key '<engine chat ID recorded when the archive was taken>' \
  --source-quiesced
```

`--expected-engine-key` makes the import refuse a conversation that moved to
another Kai engine period after the archive was taken, so an archive is never
installed into a later period. Pass the key recorded with the archive: for an
archive from the cutover export, its conversation's entry under `real` in that
capture's `sources.json` (`jq -r --arg id '<Agnes conversation ID>' '.real[$id]'
<export root>/sources.json`; the archive is
`<export root>/archives/<capture ID>/<Agnes conversation ID>.tar`), and for an
archive taken another way, the `engine_chat_id` that `--inventory` listed for
the conversation at that time. Do not import an archive whose key was not
recorded: the importer would otherwise label it with the conversation's current
period, which it cannot verify against the archive.

This needs Postgres and `chat.provider: docker`. The archive must have been
taken while the source sandbox was stopped, start at the workspace root (for
example `outputs/report.csv`; an optional `./` prefix is accepted) and include
hidden user files. A Files panel ZIP or a recursively fetched browser listing is
not a complete export.

Background import writes a verified immutable snapshot only. It never replaces
an active workspace. Publication is atomic and first-writer-only: a concurrent
import, a retry or a different archive cannot replace a prepared snapshot. An
already native conversation and a new native chat are refused. A live gateway
owner makes the import refuse: retry once the owner releases it. Any
assistant or tool answer, or a change to the captured history, after the
export invalidates the snapshot; queued user messages do not. An invalid
prepared snapshot needs operator investigation; a retry deliberately does not
overwrite it.

## Data contract and recovery

Imports reject traversal paths, duplicate entries, user symlinks/hardlinks,
non-regular files, truncated archives and transfers exceeding 10,000 files or
100 MiB of uncompressed file data. The importer never extracts tar members through
filesystem links. A workspace that exceeds these limits or contains unsupported
user entries cannot be imported, and its chat stays read-only.

Agnes regenerates managed workspace roots (`.claude`, `CLAUDE.md`,
`CLAUDE.local.md`, `snapshots`, `scripts`, `scaffolds`, `uploads` and `.agnes`); these are excluded from automatic restoration into the active user workspace. The
complete source archive and its managed files remain in the private recovery
store, including custom skills and modifications to managed scripts. Canonical
uploads, conversation messages and artifact objects stay in their existing
stores. Changes made inside managed roots are preserved for recovery but are not active
after the switch; promote custom skills through the supported skill mechanism or
move scripts into ordinary workspace paths.

Snapshots under `DATA_DIR/chat_runtime/<chat-id>/` contain checksummed immutable
file generations and a manifest tied to the exported transcript prefix and its
last message cursor. The manifest also records the Kai engine generation it was
captured in; a snapshot from an earlier runtime period is rejected even if the
text matches. The exported prefix must remain unchanged, and only queued user
messages may follow it. Older snapshots without a history cursor retain strict
full-transcript validation. Empty directories and ordinary file/directory
permission bits are restored, as are user Git repositories under the workspace
root or nested directories. Restoration replaces the user workspace, so a file
deleted in the source does not reappear from an older host copy. Previous host
entries are moved to a `previous-*` recovery directory under that same per-chat
directory before the replacement. An installation error rolls these moves back.
Keep these private recovery directories until the chat has been verified and the
normal backup retention process permits removal. The importer does not delete
database rows, uploads or artifact objects.

A successful import checks the bytes in the supplied archive; it cannot prove an
operator selected the correct source sandbox or captured every file.
