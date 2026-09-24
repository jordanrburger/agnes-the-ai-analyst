### Internal
- **Every Artifacts, design-system and artifact-watch API route now publishes a
  typed response schema** in the OpenAPI document (`app/api/artifacts_models.py`),
  so clients can generate types for them. The payloads are unchanged — the
  models omit nothing a route returned, keep timestamps in their existing
  `+00:00` form and add no keys — with one deliberate exception: the admin
  transfer-ownership route no longer echoes the artifact's stored
  `password_hash` column.
