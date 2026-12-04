### Changed

- The admin Adoption read is faster on large instances: once every recorded turn has per-day rows, it no longer looks up each session's turns one by one, and it resolves a model's price once per request instead of once per row.
