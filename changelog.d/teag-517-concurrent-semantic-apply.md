### Fixed
- **Applying the same semantic model several times at once no longer answers
  some requests with 500.** Concurrent `POST /api/semantic-models/apply` calls
  for one slug (a double submit, two admins) now each create-or-replace the
  model and answer 200; the Postgres write is serialised per model so the
  replace step cannot collide with itself.
