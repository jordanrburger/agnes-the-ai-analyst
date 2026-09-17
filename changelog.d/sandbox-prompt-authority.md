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
  and no longer advertise an email they cannot obtain. `server_info` is also
  what the prompt now names, because it is the only authority-capable tool
  present on EVERY sandbox surface: the native Docker chat spawns the `agnes
  mcp` stdio server, which has no `effective_access`, and the embedded engine
  gets foundation tools only when `kai.broker_mcp_enabled` is on (off by
  default).
- **`GET /api/me/effective-access` 500'd for every agent, chat-session and
  data-app-viewer principal.** `get_current_user` hands the route one of three
  frozen dataclasses on those surfaces and they have no `__getitem__`, so the
  route's `user["id"]` raised `TypeError`. It now answers `is_admin: false` —
  a definite no, and the truthful answer, since none of the three takes the
  Admin god-mode short-circuit — with the table diagnosis resolved from the
  principal's OWN live intersection and only the legacy per-group grant
  breakdown left empty (that one is the owner's graph, which a restricted
  principal does not hold). Reporting no tables would have understated the
  access, and `effective_access` reads a missing entry as `granted: false`.
  The route is what `server_info` above reads, and `server_info` turns a
  non-200 into an ABSENT `is_admin`, so the crash reached a caller asking
  about its own authority as "could not tell".
- **The prompt no longer promises an approval card on a deployment that has
  switched them off.** `chat.approvals_enabled=false` makes the gate deny a
  mutating admin call outright rather than raise a card, and the rendered
  prompt carries no switch context — so it now says the action is gated and
  names both outcomes instead of asserting a pause.
- **The prompt no longer hides `admin_access_picture`.** "No tool here for
  users, groups or access grants" was too broad: that tool answers which
  groups are granted which data package, and what each group can see, for an
  admin identity. The claim is now scoped to *managing* users, membership and
  grants, with inspection pointed at the tool that does it.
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
