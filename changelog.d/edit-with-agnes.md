### Added
- **Working copies for HTML artifacts, behind a rollout switch.** With
  `artifact_agnes_panel` on (it needs the artifact viewer and the edit
  operations switches), an Editor's edits made through Agnes can go to a private
  working copy of an HTML artifact instead of publishing a version. Only that
  Editor sees it; readers keep seeing the published version. Each change adds a
  revision, an earlier revision can be restored, the copy can be discarded, and
  publishing makes it a new version, refused with `409 working_copy_stale` when
  the artifact moved on since the copy started unless the publish overwrites.
  Off by default; see `docs/feature-flags.md`.
- **Working copy routes, commands and tools.** `GET` and `DELETE
  /api/artifacts/{id}/working-copy`, `POST .../working-copy/publish` and
  `POST .../working-copy/restore` read, discard, publish and roll back the
  caller's own working copy (manage access, `404` for anyone else). The edit
  route takes `to: "working_copy"` and the outline and part routes take
  `working_copy=true`. The CLI gains `agnes artifact working-copy
  show|publish|discard|restore`, `agnes artifact edit --to working-copy` and
  `agnes artifact outline --working-copy`; MCP gains `artifact_working_copy_get`,
  `artifact_working_copy_publish`, `artifact_working_copy_discard` and
  `artifact_working_copy_restore`, plus a `to` argument on `artifact_edit` and
  `working_copy` on `artifact_outline`. All of it answers
  `artifact_agnes_panel_disabled` while the switch is off. Publishing a working
  copy again after it succeeded returns the earlier result instead of `404`.
