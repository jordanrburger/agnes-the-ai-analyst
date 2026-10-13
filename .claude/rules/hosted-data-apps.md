---
paths: ["services/apps_runner/**", "src/data_apps/**", "app/api/data_apps*.py", "app/auth/data_app_viewer.py", "src/repositories/data_apps*.py", "cli/commands/data_apps.py", "app/api/mcp/foundation_tools.py", "services/scheduler/__main__.py", "app/api/broker.py", "src/repositories/data_app_tables*.py"]
---

# Hosted Data Apps
`src/data_apps/` (registry + spec builders) + `services/apps_runner/` (the sidecar that alone holds the Docker socket) host user web apps next to the data — off by default (`data_apps.enabled`), compose profile `apps`. See [`docs/architecture.md`](../../docs/architecture.md#hosted-data-apps) and [`docs/superpowers/specs/2026-07-21-data-apps-design.md`](../../docs/superpowers/specs/2026-07-21-data-apps-design.md).

A hosted app can also declare **app-owned tables** and append rows to them (`agnes app tables …`, REST `/api/data-apps/{slug}/tables*`, MCP `data_app_table*`) — the only sanctioned write-back path: rows land as parquet under the same `extract.duckdb` contract as a normal `server_only` catalog table (`app_<slug>_<table>`), readable by the app owner and Admins, Postgres-only (A3), with `agnes-config/tables.json` applied additively at deploy and a daily compaction job. See [`docs/architecture.md`](../../docs/architecture.md#hosted-data-apps) → *App-owned tables*.
