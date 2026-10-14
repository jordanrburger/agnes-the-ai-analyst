### Added
- **Session analysis now covers Claude Code and Codex sessions received over
  OpenTelemetry.** Until now, these sessions had no task category, no
  outcome and no corporate-memory signals, because session analysis read
  only uploaded transcripts. A telemetry session is analysed once it has been
  quiet for 30 minutes. Its result is filed under the same session id an
  uploaded transcript of it would use, so it fills the Outcome column in the
  sessions browser and counts once on the session analysis page. When a
  session is both sent and uploaded, it is analysed from the session store
  (which then holds both) and the uploaded file is not analysed again. Each
  run gives the telemetry sessions at most half of the per-run cap and time
  budget and uploaded files the rest, so a backlog of one cannot starve the
  other. The analysis preview for a thread reads telemetry sessions as well.
  Postgres instances only. See `docs/session-analysis.md`.

### Fixed
- **A forged upload can no longer erase someone else's session analysis.**
  Purging or retracting an uploaded transcript used to delete the analysis,
  memory signals and proposal evidence for every session id written inside
  it, unless another uploaded transcript claimed that id. A session received
  over OpenTelemetry for a different person is now spared as well.
