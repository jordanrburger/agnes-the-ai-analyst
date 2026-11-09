### Fixed
- **Deleting a collection while its files are still processing no longer leaves its tables on
  disk.** The next rebuild removes tables that were written into a collection after it was
  deleted, so uploads to other collections stay fast.
