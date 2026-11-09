### Fixed
- **Deleting a collection while its files are still processing no longer leaves its tables on
  disk.** Leftovers from earlier deletions are removed on the next rebuild, so uploads to
  other collections stay fast.
