### Changed
- **`/admin/sessions` prices a session that switched models per model.** On
  Postgres, a session whose recorded turns add up exactly to its summary is
  now charged each model's own rate card instead of charging the whole
  session at its primary model. This applies to the listing rows, the
  window's cost total and the cost trend. Such a row reports
  `cost_basis: "per_model"` with a `cost_models` breakdown, and the page
  tooltip lists the per-model costs. The KPI response adds
  `per_model_sessions` and reports `cost_basis: "per_model"` when every
  measured session was priced this way. A session whose turns do not
  reconcile, and every session on the DuckDB app-state backend, keeps the
  primary-model estimate. Its marker still says so (#2649).
