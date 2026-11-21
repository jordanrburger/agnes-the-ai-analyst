### Added
- **Artifact cards and public link previews show a screenshot of the page
  when the artifact has no picture of its own.** After a version without an
  uploaded or version image is published, Agnes photographs it in the
  background (usually within a minute) and uses the picture as the new cover
  source `rendered`; older artifacts get one gradually. Never for `viewer`
  data, live tool data or a password, and shown only to someone who passes
  the artifact's data check; setting a password or switching to `viewer`
  deletes the screenshots. Needs apps-runner and the `artifact_static_previews`
  switch; settings `render.previews.*` (TEAG-2306).
