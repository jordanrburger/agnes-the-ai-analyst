# 09 — What updates or removes evidence when a source changes?

Type: research
Status: resolved
Blocked by: 01

## Question

For each route and kind: what happens on edit, new version, rename, unshare, trash, delete,
memory retirement and table unregistration? Ticket 01 makes reads safe the moment a source
goes away. This ticket covers what keeps stored claims correct afterwards.

Check: the hook point per source, a sweep for anchors whose source is gone, which artifact
version a claim belongs to, how `file_sha256` works for a record, and stale titles on anchors.
Also define what an anchor is in `GLOSSARY.md` terms.

## Answer

**Use one reconcile sweep per source kind as the mechanism, and a few direct hooks only where stored text should go
straight away.** Reads are already safe, because ticket 01's readers answer on every read. This ticket only keeps stored
claims correct, so a late sweep means a slightly stale answer rather than a leak.

Hooks alone would miss changes. Tables, for example, leave the registry through `unregister`, `delete_internal_except`
and `delete_for_corpus`, and plugins through `replace_for_marketplace` during a sync.

### What was read

On `origin/main` at `2dd0c9305c`: spec §6 (lifecycle table) and §3 (corrections survive); migration `0029` (`corpus_files`);
`GraphPgRepository.sweep_orphans`; `app/api/collections.py` (`_purge_file_row`, `_sweep_facts_orphans_after_delete`);
`src/artifacts/service.py` (`_write_version`, `delete_live_version`, `trash`, `restore`, `purge`, `notify_changed`);
`src/repositories/memory_items_pg.py` (`retire`); `table_registry_pg.py`; `metrics_pg.py`;
`marketplace_plugins_pg.py` (`replace_for_marketplace`); `GLOSSARY.md`. Nothing was run. This is a design from reading,
so the sweep's cost has not been measured.

### How the sweep works

For each source object, the sweep hashes the fields its claims are derived from, and compares that with its anchor.

| Result | Action |
|---|---|
| Hash matches | Nothing. No claim is touched. |
| Hash differs | Replace that anchor's claims and update its name, in one transaction, then run `sweep_orphans`. This is the "content changed" row of spec §6. |
| Source is gone | Delete the anchor. Claims cascade, then `sweep_orphans` runs. |
| Source has no anchor | Create one. |

No step calls a model. A rollout switch being off stops the sweep along with the read arm.

**`file_sha256` for a record is this hash.** `corpus_files.sha256` is required but has no foreign key to a blob, and
`storage_path` can be null. `_purge_file_row` only touches blobs that have a `storage_path`, so an anchor has none to
delete. `claims.file_sha256` takes the same value, and spec §6 notes no query compares it.

**Three guards, because a sweep deletes:**

1. It checks that a source exists by reading the source's own table, never through a reader. A reader answers for one
   caller, so an empty answer would look like everything had gone.
2. An error reading a kind stops that kind's sweep and deletes nothing.
3. If a run would delete more than a set share of a kind's anchors, it stops and reports. The share is a build-time
   number. A failed marketplace sync or a half-finished migration should not empty the graph.

### What each event does

| Event | What happens | Written by |
|---|---|---|
| Edit | Hash differs, claims are replaced. | Sweep |
| New artifact version | Claims belong to the artifact's `head_version`, one anchor per artifact rather than per version. A new version that moves the head changes the hash. One that doesn't changes nothing. | Sweep, plus an optional hook where `_record_version_event` sees `head_moved` |
| `delete_live_version`, or a pinned head changing | Same as a new version. | Sweep |
| Rename | Node keys use the source's stable id, never its title, so a rename doesn't split a node. The anchor's name and the node's alias update. | Sweep |
| Unshare | Nothing is written. The reader stops admitting the anchor at once, and a re-share restores it at no cost. | None |
| Trash | Nothing is written. Trashed artifacts are outside the reader, and `restore` brings the claims back. | None |
| Artifact purge | Anchor deleted, after the purge commits. | **Hook**, with the sweep as backstop |
| Memory retirement | Anchor deleted. The reader already admits only active items. | **Hook**, with the sweep as backstop |
| Table unregistered, metric deleted | Anchor deleted. | **Hook** on the main path, with the sweep for the others |
| Plugin or skill gone after a marketplace sync | Anchor deleted. | Sweep, run after the sync |
| Agent deleted | Anchor deleted. | Sweep |
| Entity list row renamed | Same id, so the same node gets a new name. | Sweep |
| Entity list row removed | Its anchor goes, and links to it go with it. | Sweep |
| Access policy attached to an entity-list table | The list reader refuses at once, so its names are hidden. The next sweep removes them. Ticket 06 requires this. | Reader, then sweep |

Hooks delete after the source's own commit and never fail the source's operation. A failed hook is caught by the next
sweep. `purge` in particular keeps its single-transaction rule, and the anchor delete stays outside it.

**Corrections.** Corrections survive deletion of their evidence (spec §3) and are read at query time, so a re-derived
claim does not bring back a subject marked `wrong`. Stable node keys keep them attached across a rename.

**Dates.** A record claim's `document_date` is the source's server-side update time, never a value an author supplies.

### Other routes

- **Declared (held):** a new head re-runs the free substring gate against the new text. A quote still present stays, and one
  that is gone is dropped. No tokens are spent.
- **Extracted:** unchanged, per spec §6.
- **Memory:** an edit makes a new revision, which changes the hash and replaces the claim.

### When it runs

Start with a sweep per kind on the existing scheduler, hourly on the internal instance, using only each source's update
time or version number to skip unchanged rows. The build should time it. One writer per kind is enough, which ticket 12
measured as well within limits.

### Glossary

Anchors are never shown to anyone, so "anchor" stays out of `GLOSSARY.md` and in the code. Spec §6 already uses the word
for a document's `source_stable_id`, so the code should say "source anchor". The glossary needs two changes, made in the
build PR under rule 17:

- A new entry: **Source Record** — a table, metric, artifact, skill, plugin, agent, memory item or entity-list row that a
  Claim cites instead of a Document.
- **Claim** currently reads "One Document asserting one thing". It should say "One Document or Source Record".

### What this does not settle

- The sweep's interval and the deletion share, which depend on timings not yet measured.
- How a citation to a Source Record reads in chat, which the map lists as not yet specified.
