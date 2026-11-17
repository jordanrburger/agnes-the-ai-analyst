### Added
- **Point an instance at a Vertex project without an admin login.** `POST /auth/llm/provision`, authenticated
  by the instance's `X-Bootstrap-Token` like `/auth/ops-export/provision`, sets chat's and the main AI
  provider's Vertex project and region and, when asked, the Vertex billing labels and their switch and turns web
  chat on, through
  the same validated and audited save as `/admin/server-config`. It writes nothing else, an identical repeat
  changes nothing, it does not turn on chat an admin has turned off, and it answers `{changed, restart_required}` so
  the operator restarts only when chat's provider or its on/off state changed.
