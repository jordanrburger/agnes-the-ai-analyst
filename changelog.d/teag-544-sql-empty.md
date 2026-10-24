### Fixed
- An empty query (`POST /api/query` with a blank, whitespace-only, comment-only or `;;;` statement) is now refused with
  `400 sql_empty` ("Enter a SELECT statement") instead of `sql_not_inspectable` advice to split the query. The refusal
  still blocks the request; the access-rule checks are unchanged.
