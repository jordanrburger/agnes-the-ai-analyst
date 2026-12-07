### Fixed
- **`agnes update` no longer fails its whole global stage when Codex refuses
  one plugin.** A plugin whose `plugin.json` Codex cannot read is named in the
  `codex/plugins` row as refused, with Codex's reason, while the other plugins
  install and the session-start sync warning stays quiet; it is tried again on
  each run. Other Codex install failures are still reported as errors. The
  expected plugin version now comes from `.codex-plugin/plugin.json` when a
  plugin has one, so such a plugin is no longer reinstalled on every run.
  The `global` stage in `update.log` now also carries the detail of every
  `drifted` row, not only of `error` rows.
