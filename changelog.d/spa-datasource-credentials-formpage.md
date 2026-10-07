### Changed
- `GET /api/admin/datasource-secrets` now also returns `vault_key_configured`, so a client can tell an instance that cannot store secrets apart from one that simply has none stored. The secrets status, the Workspace Client ID check and the BigQuery connection test now publish typed responses in the API reference.

### Internal
- The `FormPage` archetype gained select, write-only secret (stored / not stored, environment-pinned) and read-only fields, plus per-section badges, an intro slot and a "Test connection" action. A React head for Instance secrets (`/admin/datasource-credentials`) is built on it and staged behind `spa: false`; users still see the existing page.
