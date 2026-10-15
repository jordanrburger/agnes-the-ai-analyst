### Fixed
- **`agnes update` no longer replaces a workspace file you edited when the
  template did not change it.** Every new commit in the Initial Workspace
  Template used to back up each analyst-edited template file to
  `<name>.bak.<timestamp>` and overwrite it with the template copy, even when
  that commit left the file alone. The 3-way merge now keeps the on-disk copy
  whenever the new template content equals the recorded baseline; a file both
  you and the template changed is still backed up and updated as before, and
  `agnes init --force` still resets every edited template file (with a backup).
  See `docs/initial-workspace-override.md`.
