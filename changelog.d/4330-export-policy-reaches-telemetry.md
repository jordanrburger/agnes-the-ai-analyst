### Added
- **A workspace set to `session_content_export: false` now keeps its sessions' content out of live session telemetry too, behind `features.telemetry_honours_content_export` (off by default).**
  A session started in that workspace is marked private as it starts: the server erases its content and keeps its
  usage, so a group's telemetry requirement is still met, and it gets no analysis and no memory signals. Content sent
  in the seconds before the mark is erased by it, not prevented. `agnes telemetry status` says the policy covers only
  this workspace and that sessions in other folders are unaffected. Claude Code applies it to sessions started in the
  workspace folder itself; Codex also covers subfolders, once its hooks are trusted. An existing workspace picks the
  hook up on `agnes update`. See [Privacy and your data](/documentation/privacy-and-your-data).

### Fixed
- **A session marked private no longer costs an analysis call when it runs a slash command.** The store pass of
  session analysis skips a session its owner marked private; before, the slash command's name reached the model.
