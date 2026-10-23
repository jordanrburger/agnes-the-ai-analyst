### Fixed
- **The Database backend admin page now links to documentation that exists on the instance.** The "runbook" link pointed at `/docs/postgres-cutover-runbook`, which answered 404 because `docs/` is not in the image. It now opens a new admin guide page, `/documentation/admin-database-backend`, covering how to migrate, cancel and recover. (TEAG-540)
