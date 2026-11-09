### Fixed
- **Graph extraction now counts the facts a corrective retry fails to return.**
  A failed fact counts as recovered only when the retry returns a verbatim fact
  with the same identity (an entity by its id, a relationship by its source,
  type and target); every other failed fact is counted in
  `facts_quotes_dropped`. Before, a retry that re-emitted unrelated or
  already-kept facts reported no drops while the failed facts were lost. A
  retry fact that repeats a fact already kept is no longer added twice. The
  same rule applies to the live and Batches API retries and to tables
  extracted in parts.
