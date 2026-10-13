### Added

- `GET /api/admin/users/{user_id}/shares` lists what a person owns and shares (data packages, agents, artifacts and the like), the same list the admin person page shows.

### Internal

- Staged React head for `/admin/users/{user_id}` (`spa: false`); the Jinja page is also served at `/_legacy/admin/users/{user_id}`.
