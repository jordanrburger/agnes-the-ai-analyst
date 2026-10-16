### Added
- **Notes on deployments.** The owner or an admin can attach a free-text note (up to 500 characters) to a hosted app's deployment-history row, for example "first version, do not roll back": `PATCH /api/data-apps/{slug}/deployments/{id}` with `{"note": "..."}` (empty clears it), CLI `agnes app deployments note <slug> <id> [TEXT] [--clear]`, MCP `data_app_deployment_note`, and an Add/Edit note action on every row of the Deployments table. `note` is part of every deployment record; `POST .../approve` also accepts an optional `{"note": ...}`. Postgres backend only.
- **Revoke a deployment's approval.** `POST /api/data-apps/{slug}/deployments/{id}/unapprove` puts an approved version back to not approved so it can no longer be rolled back to (CLI `agnes app deployments unapprove`, MCP `data_app_deployment_unapprove`).

### Changed
- The Deployments section says "Not approved" / "Approved" instead of "draft", explains that only approved versions can be rolled back to, and its Details view is now a readable summary (state badges, short version, who/when/how long, the deploy check as a sentence and a findings list, the log in a scrollable box).
- Icon-only and terse buttons on the app page (approve, roll back, details, notes, remove, pencils, expand/collapse all, the menu, Open, Deploy) now show a tooltip.
- The Data identity field explains Owner and Viewer in plain words (an (i) tooltip, a description per option, a helper sentence and a warning when an owner-mode app is shared).
