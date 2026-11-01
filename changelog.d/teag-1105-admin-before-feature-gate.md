### Fixed
- **A non-admin calling an admin route now gets `403` whether or not the
  route's feature is switched on.** Forty admin routes checked their feature
  switch before the admin check, so a signed-in non-admin got the feature-off
  `404`/`409` (for example `telemetry_health_disabled` on
  `GET /api/admin/telemetry/health`, `cant_answer_reports_disabled` on
  `/api/admin/data-requests`, `facts_disabled` on `/api/admin/ontology/drafts`,
  `feature_disabled` on `/api/admin/certification-requests`) instead of
  `403 Admin access required`. Affected: Telemetry health, quiet telemetry,
  Data Requests, admin chat channels, metric and certified-query owners,
  certification requests, certified-query checks, ontology drafts, graph ingest,
  corrections and ingest runs (also under `/api/facts`), SharePoint fact
  pruning, memory proposal retargeting and promotion, design- and
  content-system examples and `POST /api/v1/agents/run-due`. Admins see no
  change.
