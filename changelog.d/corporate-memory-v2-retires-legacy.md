### Changed
- **Turning on `corporate_memory_v2` now switches the legacy corporate memory off.** While the switch is on,
  the `CLAUDE.local.md` collector, the transcript verification detector, next-action mining and memory mining
  do nothing, and the legacy `corporate_memory` section disappears from `/admin/server-config`, so an instance
  no longer pays for two memory pipelines or shows two sets of memory settings. Turning the switch off
  resumes them. See `docs/session-analysis.md` → *Memory signals*.
