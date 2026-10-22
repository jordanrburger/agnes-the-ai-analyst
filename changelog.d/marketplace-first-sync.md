### Changed
- **Git-marketplace plugins count as skill contributions on Postgres.**
  After an uncounted baseline import, the Activity center counts each plugin
  once when first observed and every observed non-empty version-string change
  in its original week. Removing and re-adding plugins does not erase history
  or count them as new again. History starts on the first successful sync
  after tracking is enabled, without historical backfill. Explicit marketplace
  deletion clears its history, so a reused registration does not inherit it.
  Shown in the Activity center's Skills section, so behind the rollout switch
  `activity_skills` (off by default).
