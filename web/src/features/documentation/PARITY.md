# /documentation/api feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja head
(`documentation_api.html`, removed in b96425a117). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] "Running version: {app_version} · Interactive reference: Swagger UI · ReDoc" above the reference — `documentation_api.html` (React: the header subtitle reads the version from `GET /api/version`; audit row U18)
