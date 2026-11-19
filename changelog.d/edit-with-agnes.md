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
