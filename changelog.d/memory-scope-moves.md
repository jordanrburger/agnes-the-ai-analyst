### Changed
- **A note moves between scopes only through one guarded door.** Sharing and unsharing an agent's note now
  go through one entry point, `src/corporate_memory/scope_moves.py`, and the repository changes a note's scope
  only with a permit that entry point issues. Sharing a note that is about the person (a default assistant's
  note) is refused with `409 memory_not_shareable`. Before, it seemed to succeed and changed nothing.
  `memory_items` gains `source_kind`, `source_ref` and `private_source_at`. A note from the person's Personal
  Knowledge Repository is never shared or written outside the person's own scope (`422 repository_derived_note`).
  A note whose source is private never leaves its owner (`422 private_source_note`). `write_memory` applies the
  same refusals, and a replacement keeps the provenance of the note it replaces. Migration
  `0416_memory_item_source`. See `docs/corporate-memory-v2.md`.
