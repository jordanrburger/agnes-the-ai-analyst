### Fixed
- **Applying the same semantic model several times at once no longer answers
  some requests with 500.** Concurrent `POST /api/semantic-models/apply` calls
  for one model (a double submit, two admins, an approval from the review
  queue) now run one after another: each creates-or-replaces the model and
  answers 200, and the projected metrics, glossary terms and column
  descriptions always match the stored document. A call that waits longer than
  the database pool timeout for another apply of the same model answers 409
  `apply_in_progress` instead; retry it.
