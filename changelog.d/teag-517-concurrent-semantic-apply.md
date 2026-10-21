### Fixed
- **Applying the same semantic model several times at once no longer answers
  some requests with 500.** Concurrent `POST /api/semantic-models/apply` calls
  for one model (a double submit, two admins, an approval from the review
  queue) now run one after another: each creates-or-replaces the model and
  answers 200, and two applies of one model can no longer interleave their
  writes to the stored document and its projected metrics and glossary terms.
  A call that waits longer than the database pool timeout for another apply of
  the same model answers 409 `apply_in_progress`, and one that cannot get a
  database connection in that time answers 503 `apply_unavailable`; retry
  either.
