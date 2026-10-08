### Removed

- **The hourly legacy import into the rebuilt corporate memory store.** The `corporate-memory-import` job, its scheduler entry and the import code are gone, so nothing is copied from the legacy corporate-memory store into `memory_items`: the new store fills only through reviewed proposals. A migration deletes any items the import already wrote (`provenance = 'legacy'`), together with their revisions and domain links. The legacy store itself is deleted in a later clean-up.
