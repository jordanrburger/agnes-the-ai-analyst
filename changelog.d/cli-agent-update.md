### Added
- `agnes agent update <slug>` changes an existing agent's settings, sends only supplied fields, and can clear its model override, monthly token budget or description. The settings PUT accepts the caller's own full-surface personal access token as well as an interactive session; other write routes remain session-only.
- `agnes agent create` can derive the slug automatically and accepts description, role, tone, greeting, status and a Library Agent Template. Create and update can read a system prompt from stdin with `--prompt-file -`; `agnes agent show` displays these settings, the prompt and its template-repo binding.

### Fixed
- Agent create and update reject invalid status values with `400 invalid_status`, preventing internal statuses from hiding agents from listings.
