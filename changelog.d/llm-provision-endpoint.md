### Added
- **Point an instance at a Vertex project without an admin login.** `POST /auth/llm/provision`, authenticated
  by the instance's `X-Bootstrap-Token` like `/auth/ops-export/provision`, sets chat's and the main AI
  provider's Vertex project and region. When asked, it also sets the Vertex billing labels and their switch,
  turns web chat on, and fills chat's and the main provider's model and chat's background model while they are
  unset, through the same validated and audited save as `/admin/server-config`. It writes nothing else, an
  identical repeat changes nothing, it does not turn on chat an admin has turned off, and it answers
  `{changed, restart_required}`: the operator restarts when `restart_required` is true, which is when chat's
  provider, Vertex project or region, model or on/off state changed.
