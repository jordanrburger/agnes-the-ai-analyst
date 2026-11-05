### Added
- **My labels on apps.** The private labels you keep on artifacts now work on apps too: tick apps in the
  Artifacts list and add a label, and the My labels filter and its counts cover pages and apps together.
  Also `agnes app label`, `agnes app labels`, `agnes app list --label`, the MCP tool `data_app_label`
  and `PUT /api/data-apps/{slug}/labels`. Anyone who can open an app can label it; nobody else sees the labels.
  Off by default behind the `data_app_labels` switch (`features.data_app_labels_enabled`).
