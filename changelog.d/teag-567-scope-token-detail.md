### Fixed
- **A scoped token used outside its surface is refused with an accurate
  reason.** A telemetry token, a data-app preview, viewer, service or git
  token sent to a route its scope does not cover now answers 401
  `Token scope does not allow this request` on the REST API and the MCP SSE
  transport, instead of `git_scope_token_not_allowed`, which named a git
  token whatever the scope was. The CLI shows that sentence instead of its
  generic "credential was rejected" line.
