### Changed
- **Telemetry health names who sent a refused request.** A telemetry request
  refused as unauthorized now records the client's `User-Agent` (shortened,
  at most 20 clients a minute) and whether it sent no `Authorization` header
  or a header that is not a `Bearer` token (with only the scheme word, never
  the value). The verdict counts every unauthorized refusal, split by reason,
  instead of only those with a known token. Shown on the Telemetry health
  page, in `agnes admin telemetry health` and its `--json`.

### Fixed
- **The telemetry receiver accepts `bearer` in any letter case**, like the
  rest of the API. A client that sent `Authorization: bearer <token>` was
  refused before.
