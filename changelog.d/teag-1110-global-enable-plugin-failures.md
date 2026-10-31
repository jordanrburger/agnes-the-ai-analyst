### Fixed
- **`agnes global enable` no longer says `plugins ok` when a plugin install
  failed.** The plugins row is now `error` with each failed plugin and Claude
  Code's reason, and the command exits 1 with "Global layer PARTIALLY enabled";
  `agnes update`'s `global` row reports the same error. When Claude Code has no
  `agnes` marketplace registered although the clone exists, `agnes global
  enable` registers the clone first, so the repair `agnes global status`
  suggests now fixes that case. `agnes refresh-marketplace` (and the
  `marketplace` step of `agnes update` and `agnes onboard`) exits 1 when a
  plugin install, update or uninstall fails instead of reporting success.
