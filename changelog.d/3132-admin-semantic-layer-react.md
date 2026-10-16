### Changed
- `/admin/semantic-layer` is now a React page: Coverage, Health, Mute and Feedback are view tabs over searchable tables, a coverage cell opens its detail in a side panel, and tagging, muting and resolving feedback happen in dialogs. The previous page stays at `/_legacy/admin/semantic-layer` for comparison.

### Internal
- `POST /api/admin/semantic-model/coverage/tags`, `POST /api/admin/semantic-layer/mutes`, `POST /api/admin/semantic-feedback/{feedback_id}/resolve` and `POST /api/admin/run-semantic-sources-refresh` now declare their response schemas; the JSON they return is unchanged. New `GET /api/admin/semantic-layer/page-context` gives the page its domains, taggable resources, feedback statuses and sync summary.
