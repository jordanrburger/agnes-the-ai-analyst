### Changed
- **A search model that keeps failing no longer slows every search.** After five failed calls in a row
  to an embedding or re-ranking address (`search.breaker_failures`), searches stop calling it for 30 seconds
  (`search.breaker_pause_seconds`) and answer from words at once, then one call tries it again and a success resumes
  normal use. `agnes admin search-models check` still calls the model, shows the pause and its last error, and a
  successful check ends it. Indexing is not paused.
