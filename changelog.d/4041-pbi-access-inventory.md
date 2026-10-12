### Added
- **`scripts/pbi_access_inventory.py` — a read-only inventory of what Power BI enforces.** Run with a client-owned
  service principal against the client's own tenant, it lists per workspace and dataset the RLS roles with their
  members and DAX filter expressions, the reports and apps using the dataset, the data sources with the warehouse
  tables recovered from the Power Query expressions, and app users with access rights, then groups the filter
  expressions into normalised patterns with a count per pattern — the number a consultant needs to write each
  pattern as one warehouse mapping table that Power BI dynamic RLS and Agnes table access policies both read.
  Principals are hashed by default (`--no-redact` for a bundle that stays with the client); app audiences are
  marked `not_exposed_by_api` because no Power BI or Fabric REST endpoint lists them. The API research, the
  tenant-admin runbook and the inventory's limits are in `docs/power-bi-access-inventory.md`.
