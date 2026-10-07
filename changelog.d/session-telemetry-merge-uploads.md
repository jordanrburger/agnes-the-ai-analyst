### Added

- A coding-agent session that arrives both as telemetry (OpenTelemetry) and as an uploaded transcript now appears once in the admin overviews, whichever arrives first, labelled "Uploaded + telemetry" (`source` value `telemetry+upload`). The uploaded transcript wins for the rows it has; telemetry keeps what the transcript lacks, such as subagent model calls, and a Codex transcript replaces the telemetry rows. Sessions whose telemetry and transcript belong to two different verified accounts stay two rows, and `duplicate_summaries` in the telemetry ingest status counts them. Requires the Postgres app-state backend; uploads for sessions without telemetry are processed exactly as before. Sessions that were already two rows before the upgrade merge after `agnes admin telemetry reprocess`.

### Internal

- The usage processor hands a session's own transcript file to the session store when telemetry for the session already exists, and the session projection adopts an earlier uploaded file when telemetry arrives later.
