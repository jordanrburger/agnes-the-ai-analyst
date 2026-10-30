### Added
- **`agnes admin wallet merchant show <id>`** shows one Merchant with its
  status, limits and spend, backed by the new
  `GET /api/v1/wallet/merchants/{merchant_id}` (`404 merchant_not_found`).

### Changed
- **The corporate memory review API refuses while corporate memory is off.**
  Every `/api/memory/*` route answers `409 feature_disabled` when corporate
  memory is not configured or the instance runs on DuckDB, the same rule that
  already hides the Improvement pages.

### Internal
- Client-side navigation (`spa_client_navigation`, still off by default) now
  runs every page's switch, access and missing-record checks in the browser:
  the bootstrap carries one `flags` object built by the same functions as the
  shell's checks, and a page's own values (settings areas, memory review roles,
  Artifact settings, the chat composer, the personal agent and Home features,
  the password state) come from `GET /api/page-data/*` and `/api/me/profile`
  instead of the per-route bootstrap (TEAG-497).
