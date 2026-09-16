### Fixed
- **The chat sandbox prompt no longer tells every caller they are not an
  admin.** `resolve_prompt_user()` resolves admin authority through
  `is_user_admin` — the choke point every admin gate is built on, so a prompt
  rendered under an active view-as describes that authority — instead of
  reading an `is_admin` column the `users` table does not have, which made the
  shipped template's admin branch unreachable and told admins they were not
  admins while `admin_*` tools worked in the same session. The admin section is
  now identical for every account and points the agent at `effective_access`
  rather than stating its authority as fact.
- **`server_info` read `/api/me`, a path the server does not serve**, so its
  advertised `user_email` was never populated — in both the streamable tool and
  the `agnes mcp` stdio twin. Both now report `is_admin` from
  `GET /api/me/effective-access` (absent, never `false`, when that read fails)
  and no longer advertise an email they cannot obtain.
- **The sandbox prompt claimed there is no `agnes` binary.** True only for a
  CLI-less sandbox image; the default one stages the CLI wheel per spawn, so the
  claim contradicted the same document's own `agnes catalog` / `agnes query`
  workflow. The statement now follows `has_cli`, and the CLI render names the
  call that really is refused for every account — an admin mutation
  (`admin_mutations_require_interactive_auth`) — instead.

### Added
- A design spec for per-agent permission rules over Agnes tools
  (`docs/superpowers/specs/2026-09-02-chat-admin-authority-signalling-design.md`),
  ported from the Claude Code permission model. Nothing implements it yet.
