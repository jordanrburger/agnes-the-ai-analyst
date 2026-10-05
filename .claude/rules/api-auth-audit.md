---
paths: ["app/api/**", "app/auth/**", "app/resource_types.py", "src/audit_events.py", "src/audit_posture.py", "src/audit_helpers.py"]
---

# API routes, authorization and audit

A route is done when it has one authorization policy, an audit posture and
its CLI, MCP, docs and smoke coverage; CI reports misses one shard at a time.

1. Gate with `require_admin` (app-level changes) or
   `require_resource_access(ResourceType.X, "{param}")` (an entity) from
   `app/auth/access.py`, a plain authenticated dependency only for
   self-service, or a reasoned `_EXEMPT` in `tests/test_route_auth_guard.py`;
   never a hand-written role or group check. Check: that test (some auth),
   `scripts/verify_syncmap.py` (warns on authentication-only entity routes).
2. Add a resource type as a `ResourceType` member plus a `ResourceTypeSpec`
   with `list_blocks` in `RESOURCE_TYPES`; never rename a member, as its value
   is stored in `resource_grants`. Check: `scripts/verify_syncmap.py`.
3. Declare the route's posture in `src/audit_posture.py` (`POSTURE`,
   `READ_POSTURE` or `WS_POSTURE`): a `CATALOG` action named
   `domain.object.verb` for the domain effect, or `exempt:<reason>` from
   `EXEMPT_REASONS`; a read returning data, secrets, another user's data or the
   audit trail gets a real action. Check: `tests/test_audit_route_posture.py`,
   `tests/test_audit_read_posture.py`.
4. Let `AuditFallbackMiddleware` emit the declared action; call `log_safe` in
   the handler only to say more, never both, and never `audit_repo().log()`.
   `params` hold ids, counts and hashes, never prompts, SQL, bodies or secret
   values. Never rename a `CATALOG` key; use `LEGACY_ALIASES`. Check:
   `tests/test_audit_catalog.py`.
5. Reach a new `/api/*` route from a CLI command (`cli/commands/`, via
   `cli/client.py`) and an MCP foundation tool (`app/api/mcp/foundation_tools.py`
   + `FOUNDATION_TOOL_NAMES`), or classify it `_EXEMPT` with a reason; vault and
   credential writes are never MCP-exposed. Check:
   `tests/test_documentation_api_triple_surface.py`, `tests/test_mcp_tool_parity.py`.
6. Add the path to `docs/api-reference.md`, smoke it on both backends in
   `tests/db_pg/test_endpoints_smoke.py` (or a justified `KNOWN_UNTESTED`), and
   run `make update-openapi-snapshot` (it also regenerates `schema.d.ts`).
   Check: `tests/test_api_docs_coverage.py`, that smoke file, `verify_syncmap.py`.

Full detail: `.claude/skills/agnes-conventions/references/endpoint-rbac.md`,
`.claude/skills/agnes-conventions/references/audit.md`, `docs/RBAC.md`.
