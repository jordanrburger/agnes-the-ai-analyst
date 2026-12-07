### Changed

- **The admin Adoption pages and the usage report read about twice as fast on a large instance.** A background job
  fills in per-day turn rows that were never rolled up; once every file has them, the read stops looking up each
  session's turns one by one. A model's price is resolved once per request instead of once per row.
