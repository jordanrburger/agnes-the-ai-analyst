### Added

- `GET /api/users/summary` returns the headline numbers of the Users page (total accounts, allowed sign-in domains, number of Google-synced groups) for admins.
- A user's group memberships (`groups[]` on `GET /api/users` and `GET /api/users/{id}`) now carry `display_name`, the shortened Workspace name for Google-synced groups.

### Changed

- `POST /api/users/{id}/reset-password` declares its response (`reset_url`, `email_sent`) in the OpenAPI schema. The payload is unchanged.
