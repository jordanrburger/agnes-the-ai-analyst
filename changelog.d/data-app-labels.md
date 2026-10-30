### Added
- **My labels on apps.** The private labels you keep on artifacts now work on apps too: tick apps in the
  Artifacts list and add a label, and the My labels filter and its counts cover pages and apps together.
  Also `agnes app tag`, `agnes app tags`, `agnes app list --tag`, the MCP tool `data_app_tag`
  and `PUT /api/data-apps/{slug}/tags`. Anyone who can open an app can label it; nobody else sees the labels.
  Off by default behind the `data_app_labels` switch (`features.data_app_labels_enabled`).
