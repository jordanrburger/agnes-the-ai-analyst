# MCP sources: enable, then connect

Date: 2026-10-06
Status: agreed direction (Jordan Burger, 2026-10-06); slice S1 in build
Builds on: #2828 / PR #2881 (catalog + connect panel), #3481 (My connections redesign), #3407 (personal connections research)

## Goal

Setting up an external MCP server should work the way connectors work in Claude:

1. An admin finds the service in a searchable list and **enables** it for some groups. That is the whole admin job.
2. Each person in those groups sees it on their connections page, clicks **Connect**, signs in with their own account, and its tools are available to them and their agents.

No tool-by-tool registration before anyone can connect, no second visit to the source page, no guessing a URL for a known service.

## What stands in the way today

Measured against `main` at `9ac6c01be` (the catalog merge).

- **Chicken-and-egg for sign-in servers** (48 of 74 catalog entries). A server's tools can only be read with a person's token, so the connect panel stops at "Nobody has signed in yet, so no tools are available" (`web/src/features/mcp-sources/ConnectSteps.tsx::OAuthDone`). Members cannot see the source until a tool is granted to them: My connections lists a `per_user` source only when the person holds a granted tool, a stored credential, or is an admin (`app/services/per_user_connections.py::connection_statuses`), and the authorize route refuses with `not_granted` on the same rule (`app/api/mcp_user_secrets.py::_require_source_grant`). So an admin must connect their own account, discover tools, register them and grant groups on the Detail page before any member can start: about 3 pages, 2 redirects and 6+ steps.
- **Grants are per tool.** The source-wide grant (`POST /api/admin/mcp-sources/{id}/grants`) covers only tools registered at that moment; a tool that appears later needs another call. Write tools need a per-tool, per-group `allow_mutating` opt-in.
- **Per-customer URLs.** Salesforce, Snowflake, Databricks, NetSuite and others are left out of the catalog because their endpoint differs per customer, so the builder asks the admin for a URL it cannot know.
- **The builder ignores the catalog.** Naming a known service in `/admin/mcp-sources/new` still asks for transport, URL and auth by hand.

## Design

### Member Access (new concept)

A **Member Access** is a standing rule on one MCP source: these groups get every tool this source offers, including tools found later; write tools are included only if the admin allowed them.

- One row per source in a new Postgres-only table `mcp_source_member_access`: `source_id` (FK `mcp_sources.id`, cascade), `allow_writes` (bool, default false), `updated_by`, `updated_at`.
- The groups are not stored on the row. They are the source's `mcp_source` resource grants (`resource_grants`, `ResourceType.MCP_SOURCE`), the existing "who may see this server" knob. Setting Member Access replaces that grant set with exactly the chosen groups.
- Tool grants are derived and kept in step: for every enabled tool of the source and every Member Access group, a `tool_grants` row exists; `allow_mutating` is true exactly when the tool is mutating and `allow_writes` is on. The rule applies when a tool arrives (discovered, registered by an admin, or re-enabled) and when a group joins (Member Access PUT or a grant on `/admin/access`); a per-tool grant an admin edits or revokes later stays as edited until Member Access is saved again, which re-applies the rule to every tool. A group that loses the source's grant loses its tool grants on that source; the last group cannot be removed from `/admin/access`, because a source with no grant is visible to everyone. Tool grants to groups that never held the source's grant are left alone.
- A source without a Member Access row behaves exactly as today. Nothing is migrated or backfilled: legacy sources whose tools were deliberately never granted stay that way.

### Tools are found when the first person connects

When someone stores a credential on a source that has a Member Access — the OAuth callback after a token is saved, or `PUT /api/mcp/sources/{id}/my-secret` — Agnes lists the source's tools under that person's credential and registers the ones it does not know yet, then applies the Member Access grants. The same runs when an admin sets Member Access (under the admin's own credential for a `per_user` source, or the shared credential).

- Registration mirrors the connect panel: `tool_id = {source_id}__{name}`, `mode = passthrough`, `mutating = not read_only` (a tool the server does not mark read-only counts as a write). `exposed_name` is the upstream name when it is free; a name that is an Agnes tool's or already exposed by another tool becomes `<source name>_<name>`, and a tool with no free name is skipped and logged. Plain names are assigned before prefixed ones, so a prefix never takes a name the same server also offers.
- Discovery only adds. It never re-enables a tool an admin disabled, never changes an existing row, and never removes a tool the server stopped listing (drift is #3384). To hide a tool for good an admin disables it; a deleted tool comes back on the next connect.
- Best effort, bounded by a timeout. A failure is logged and audited and never fails the connect: the person is connected, and the next connect or the admin's "Discover tools" tries again.
- The upstream server's tool names and descriptions are untrusted input, exactly as with the admin's introspect today; nothing here widens what reaches an agent beyond what the admin's Member Access already allows.

### Members see an enabled source before it has tools

A member in a Member Access group sees the source on My connections and may connect to it, even before any tool exists. `_require_source_grant` and `connection_statuses` accept "the source has a Member Access and the caller's groups hold its `mcp_source` grant" alongside today's rule. Calls are unchanged: a tool call still needs a tool grant, which discovery creates.

### Write tools

Off by default. One switch per source (`allow_writes`) turns every write tool on for the Member Access groups. Per-tool grants stay available for finer control.

### Surfaces (S1)

| Surface | What |
|---|---|
| REST | `GET`, `PUT`, `DELETE /api/admin/mcp-sources/{source_id}/member-access` (`require_admin`). `PUT` body `{group_ids: [...], allow_writes: bool}`; response reports the groups, `allow_writes`, tools discovered and grants written. |
| CLI | `agnes admin mcp source member-access show|set|clear <source>` (`set --group <g>... [--allow-writes]`). |
| MCP | Exempt: admin configuration writes are not MCP-exposed. |
| Web | None in S1. S2 makes the catalog panel's Enable call `PUT member-access`; the Detail page gets a control there too. |
| DuckDB app-state | Typed 501 (`requires_postgres_backend`) on the endpoints; the connect-time hooks are no-ops. |
| Audit | `mcp_source.member_access.set`, `mcp_source.member_access.clear`, `mcp_source.tools.discovered` (actor = the person whose connect triggered it). |

## Slices

| Slice | What | Owner |
|---|---|---|
| **S1** | Member Access + discovery on connect + pre-tool visibility (this document) | this branch |
| S2 | Catalog panel: "Enable" replaces the tools and groups steps; defaults Everyone, writes off; Detail page control | MCP sources team, after #3507 |
| S3 | Member Connectors page on the React My connections (#3481): logo, display name, Connect, result step | MCP sources team, after #3522 |
| S4 | Catalog entries with per-customer URL parameters (Salesforce, Snowflake, Databricks, NetSuite) | open |
| S5 | The builder consults the catalog when a known service is named | open |

## Out of scope

- Members registering their own servers (#3407).
- Showing a pre-tool source in the Library (`/library` lists sources through their tools; it picks the source up as soon as the first connect discovers them).
- Removing tools the upstream no longer lists.

## S1 build order

1. Alembic revision `mcp_source_member_access`, SQLAlchemy model, PG-only repository + registry entry.
2. `app/services/mcp_member_access.py`: read/apply Member Access, sync tool grants, discover-and-register.
3. Admin endpoints + typed models; audit catalog + posture; API reference; OpenAPI snapshot; smoke list; triple-surface classification.
4. Hooks: OAuth callback, `set_my_secret`, and `PUT member-access`.
5. Visibility: `_require_source_grant`, `connection_statuses`.
6. CLI `member-access` commands.
7. `GLOSSARY.md` (Member Access), `app/user_docs/admin-guide.md`, changelog fragment.
8. Tests: repository contract, grant sync (add, narrow, writes on/off, untouched foreign grants), discovery (adds only, never re-enables, failure tolerated), visibility before tools, DuckDB 501, CLI.
