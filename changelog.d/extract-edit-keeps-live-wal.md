### Fixed
- **An extract edit that fails or is interrupted while publishing no longer loses changes held only in the extract's write-ahead log.** The log is set aside instead of deleted, restored if the publish fails, and recovered by the next edit after a crash; a log that belongs to an older version of the file is discarded rather than replayed, so no row is duplicated.
