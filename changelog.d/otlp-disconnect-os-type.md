### Added
- **Telemetry sessions record the client's operating system.** A session received over
  OpenTelemetry keeps the client's `os.type` (`darwin`, `linux`, `windows`) as `os_type` on
  `/api/admin/sessions` `list` and `search` rows and in `agnes admin sessions list --json`, so
  sessions from one kind of machine can be told apart when a rollout misbehaves on one platform.

### Fixed
- A client that gives up mid-upload on `POST /api/otlp/v1/{signal}` (its exporter timeout fired
  while the server was slow) no longer produces a `500` with a traceback; the request ends
  `400 otlp_client_disconnected` and one warning line names the signal and the declared size.
