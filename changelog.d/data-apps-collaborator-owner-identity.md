### Fixed

- A collaborator can no longer flip a hosted app's data identity to `owner` (every viewer sees the owner's own data access) — only the app's owner or an Admin may make that change (403 `collaborator_cannot_grant_owner_data_access`). A collaborator may still narrow it to `viewer`.
