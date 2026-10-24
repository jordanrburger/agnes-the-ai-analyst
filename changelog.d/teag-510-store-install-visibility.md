### Fixed
- **Store routes no longer confirm that someone else's private item exists.**
  Install, status, edit, restore-version, verification request and delete on a
  store item the caller cannot see now answer `404 entity_not_found`, the same
  as for an id that does not exist and as the detail and rate routes already
  did, and composing a plugin from it answers `component_not_found` like a missing
  component; installing someone else's private or archived item used to answer
  `409 entity_not_approved` and the owner-only routes `403 not_owner`.
