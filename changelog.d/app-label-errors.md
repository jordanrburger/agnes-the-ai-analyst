### Fixed
- **App label errors say "label".** Setting an invalid label on an app now returns `400 invalid_label` with a message that talks about labels, not tags (`PUT /api/data-apps/{slug}/labels`, `GET /api/data-apps?label=`, `agnes app label`, MCP `data_app_label`).
