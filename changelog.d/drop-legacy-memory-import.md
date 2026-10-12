### Removed

- **The hourly legacy import into the rebuilt corporate memory store.** The `corporate-memory-import` job, its scheduler entry and the import code are gone, so nothing is copied from the legacy corporate-memory store into `memory_items`: the new store fills only through reviewed proposals. A migration deletes the items the import already wrote that no reviewer has since revised, together with their revisions and domain links; an imported item a reviewer updated through a proposal is kept. The legacy store itself is deleted in a later clean-up.
