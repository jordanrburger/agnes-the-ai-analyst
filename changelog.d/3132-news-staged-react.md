### Added

- `GET /api/news` returns the latest published news as stored, sanitized HTML for any signed-in user (404 when news is off or nothing is published).

### Internal

- `/news` has a staged React head (`spa: false`); users still see the Jinja page, now also reachable at `/_legacy/news` for the parity gate.
