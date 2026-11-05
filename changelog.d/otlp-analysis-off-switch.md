### Added
- **Admins can stop session analysis of telemetry sessions without stopping uploads.** Turn off
  **Analyse telemetry sessions** under Session analysis in Instance settings (the
  `session_analysis_telemetry_sessions` switch, on by default). While it is off, a session received
  only as telemetry costs no AI call and gives no facets or memory signals, uploaded sessions and
  chat conversations are still analysed, and a session with both telemetry and an uploaded file is
  analysed from the file alone. It takes effect with no restart, stops new analysis only and deletes
  nothing: existing facets, topics and memory signals stay, and purge still removes them. Turned
  back on, waiting sessions are analysed, and a session already analysed from its file is analysed
  again only if telemetry added something the file lacks. `/admin/session-analysis` and
  `GET /api/admin/session-analysis/status` (`telemetry_sessions`) say when it is off.
