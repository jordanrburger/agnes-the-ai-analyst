### Added

- **Ops export.** An instance can now push its operating numbers (the same aggregates the `agnes_ops_*` views hold, plus its version and health) to one Keboola Storage bucket once a day instead of waiting for the operator to pull them. It sits behind its own `ops_export` switch, off by default and independent of `maintainer_ops`; its settings are the `ops_export` section of `/admin/server-config` and its Storage token is a write-only vault secret. A run deletes and re-sends the recent days of the daily tables so a status that changed leaves no stale row, upserts the snapshot and list tables, and tracks a watermark per table so one failing table never stops the others. Admin routes `GET /api/admin/ops-export/status`, `POST /api/admin/ops-export/runs`, `POST /api/admin/ops-export/setup` and `PUT|GET|DELETE /api/admin/ops-export/token`, and `agnes admin ops-export status|run|token|setup`. Needs the Postgres app-state backend. See the Ops export page of the product documentation.
- `POST /auth/ops-export/provision`, authenticated by the instance's `X-Bootstrap-Token`, lets the operator configure the export without an account or session. It turns the export on only when the instance never stated a value: an admin who switched `ops_export.enabled` off, or cleared the token (which now writes `enabled: false`), gets `409 opted_out` and nothing changes.

### Changed

- Product documentation, `SECURITY.md`, the on-prem outbound list and the observability guide now say that the operating numbers can also be pushed (the ops export), and that turning `maintainer_ops` off does not stop it.

### Internal

- The `instance.yaml` overlay writer moved from `app/api/admin.py` to `app/instance_overlay.py` (the old names still resolve), and the payloads of `/api/version` and `/api/health` are plain functions the export reuses.
