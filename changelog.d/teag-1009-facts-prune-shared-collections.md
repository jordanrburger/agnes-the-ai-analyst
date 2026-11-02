### Fixed
- **`agnes admin sharepoint facts-prune-excluded` now works with two connections on one collection.** It used to skip every collection another SharePoint connection also routes into, so it removed nothing there. A file in a shared collection is now pruned when every connection routing into that collection excludes it, because then none of them will extract it again. `shared_collections_skipped` now counts only collections where another connection has no exclude paths, and the command refuses while a facts pass or a submitted batch is in progress for any connection feeding a collection it would prune. Behind the existing `facts_exclude_paths` switch.

### Added
- `scripts/ops/facts_prune_rehearsal.py` rehearses a prune on a scratch database restored from a dump, using the same selection, delete and sweep code, and reports wall time and counts. It only counts unless given `--apply`, and refuses a database named `agnes`. See `docs/sharepoint-extraction.md`.
