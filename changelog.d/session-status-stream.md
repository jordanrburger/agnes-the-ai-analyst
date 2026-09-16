### Added

- **Per-user session status stream** — `POST /api/chat/status/ticket` + `WS /api/chat/status/stream` push a `session_status` frame (`running` / `awaiting_approval` / `awaiting_answer` / `idle` + outcome) whenever any of the caller's conversations changes state, and `GET /api/chat/sessions` carries the latest `status` per row; this is what the rail's status icons and browser notifications ride on.
