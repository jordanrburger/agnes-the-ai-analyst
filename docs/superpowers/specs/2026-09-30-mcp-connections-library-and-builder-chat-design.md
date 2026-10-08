# MCP connections in the Library and in the builder conversation

Date: 2026-09-30
Status: draft, awaiting review
Related: issue #2824, PR #3089 (manual attach in the builder's Capabilities
step), `2026-09-15-desktop-web-ia-parity-design.md` §3.3 and §5.1 (the
Library's section list and wire contract, which this document amends).

## Problem

An MCP source an admin registers is a capability in the plain sense: it
changes what an agent can do. Two surfaces that are supposed to show
capabilities do not show it.

1. **The Library.** Its lede says "Everything here is what your agents can
   draw on", and its Capabilities tab lists Skills, Plugins and Agent
   templates. The section list is a closed vocabulary (`_SECTION_ORDER`,
   `LIBRARY_DISPATCH` in `app/library_model.py`) and has no kind for an MCP
   source. A member has no page that answers "which external systems can my
   agents reach": `/me/connections` lists only the sources that need a
   personal sign-in, and `/admin/mcp-sources` is admin-only.
2. **The agent builder.** A builder-created agent starts with
   `connections_mode="selected"` and an empty connection scope, so it reaches
   no MCP source. PR #3089 adds the manual way to attach one in the
   Capabilities step. The builder conversation, which already picks plugins
   and skills from what the owner describes, still cannot pick a connection.

## Goals

- A member sees, in Library → Capabilities, every MCP source their agents can
  reach, what tools it brings, and whether a personal sign-in is missing.
- The same rows are served by `GET /api/library`, `agnes library` and the
  `library_*` MCP tools, because all of them read one derivation.
- The builder conversation can add a connection to the draft when the owner
  describes work in an external system.

## Non-goals

- Registering, editing or granting MCP sources. That stays in
  `/admin/mcp-sources` and `/admin/access`.
- Adding or removing a source per agent from the Library. The default agent
  reaches every source its owner can, so there is nothing to toggle there;
  per-agent scope is edited in the builder.
- A connect flow inside the Library. A row that needs a sign-in links to
  `/me/connections`.
- The manual picker in the builder. That is PR #3089.

## Part 1: Library → Capabilities → Connections

### Vocabulary

| Thing | Value |
|---|---|
| Section key and wire `kind` | `mcp_source` (the `ResourceType` spelling) |
| Section label | Connections |
| Section hint | External systems your agents can use. |
| Tab | Capabilities, after Agent templates |
| `LIBRARY_DISPATCH` entry | `{"service": "mcp", "add": None, "remove": None}` |

"Connections" is the word `/me/connections` and the builder already use for
the same thing. It is not the data-source connection that
`agnes admin connection` manages; the section hint and the detail page say
"external systems" to keep the two apart.

### Which rows

One row per MCP source for which the caller has at least one visible
passthrough tool. The set comes from `_visible_passthrough_tools`
(`app/api/mcp_passthrough.py`) grouped by `source_id` and joined with the
enabled `mcp_sources` rows. That function is the one the chat, the builder
and the call seam already share, so the Library cannot list a source whose
tools a call would refuse. A restricted `AgentPrincipal` gets its own
connection scope from the same function, with no extra code here.

A tool grant only makes a tool visible. A tool that changes data also needs
a group whose grant allows writes, and the call gate refuses it otherwise.
Each tool therefore carries `allowed`, computed with the call gate's own
`check_mutating`, and a source is listed only when at least one of its tools
is allowed. The row counts the allowed tools; the detail lists every visible
tool and marks the ones that are not allowed.

A source with no allowed tool is not listed. An empty section is not
rendered. A failed read adds a `load_errors` entry for `mcp_source` and the
rest of the page renders.

### Row content

- `id`: the source id. `name`: the source name.
- `description`: derived, because `mcp_sources` has no description column.
  "{n} tools · Shared connection" or "{n} tools · You sign in yourself".
- On the web the row's search text also carries the tool names, so
  searching for a tool finds the row. The API's `query` keeps its contract
  and matches the name and description only.
- `owner`: workspace. `sharing`: the same projection a granted data package
  gets.
- `access`: `member: true`, `requirement: "required"`, the same pill every
  other member row wears, and both actions unavailable with
  `unsupported_kind`. This is what `_access_block` already returns for a
  kind whose dispatch entry has no `add`, so the reason vocabulary does not
  grow.
- `counts.in_stack` and the "Agents use it" toggle include these rows.
- New, additive, on rows of this kind only:
  `connection: {"scope": "shared" | "per_user", "state": "connected" |
  "sign_in_needed" | "expired" | null, "connect_path": "/me/connections" | null}`.
  `state` is `null` for a shared source. For a per-user source it comes from
  `connection_statuses` (`app/services/per_user_connections.py`), the same
  computation `/me/connections` renders, so the two pages cannot disagree.
  The web row shows a note only when a sign-in is missing or has expired.

### Detail

Every Library row needs a destination, and a row that says only "GitHub ·
12 tools" does not answer what the agent can do with it.

- Web: `GET /connections/{source_id}`, a Jinja page on `base_ds.html` using
  the shared detail scaffold (`macros/_detail.html`).
  It shows the name, whether the connection is shared or personal, the
  sign-in state with a link to `/me/connections` when one is missing, and a
  table of tools: name, description, and "Read-only" or "Can change data".
  A source outside the caller's visible set answers 404. The path is
  top-level because `/library/{slug}` and its children are collection
  routes and a second segment under `/library/` would collide with them.
- API and CLI: `_DETAIL_BUILDERS["mcp_source"]` points at a new payload
  function next to the passthrough listing, returning
  `{id, name, scope, auth_kind, state, tools: [{name, description, mutating, allowed}]}`.
  Tool input schemas are not included. The kind joins
  `_PRINCIPAL_SAFE_DETAIL_KINDS`, since the listing it reads already narrows
  a restricted principal.

### What changes together

- `app/library_model.py`: section order, tab, label, hint, kind glyph,
  dispatch entry, row building.
- `app/api/library.py`: detail builder, principal-safe kind.
- `app/web/router.py` and a new template: the detail page, with its audit
  posture declared.
- `app/web/templates/library.html`: a glyph for the kind. The section reuses
  the plugin kind colour; no new theme token.
- `cli/commands/library.py`: the kind in help text and in the `show`
  renderer.
- `app/api/mcp/foundation_tools.py`: the kind named in the `library_*` tool
  descriptions. No new MCP tool.
- `tests/snapshots/openapi.json` if the schema moves, `docs/cli-library.md`,
  the API reference, and `2026-09-15-desktop-web-ia-parity-design.md` §3.3
  (section list) and §5.1 (dispatch table row:
  `mcp_source | visible passthrough tools grouped by source | none | none`).
- `app/user_docs/`: the page that explains Library capabilities gains a
  Connections paragraph linking `/library` and `/me/connections`.
- A `changelog.d/` fragment.

### Tests

- Model: a granted source is listed, an ungranted one is not; tool count and
  derived description; the three per-user states; an agent principal sees
  only its connection scope; a failing read lands in `load_errors`; search by
  tool name.
- Page and API parity for a seeded member, as for every other kind.
- `GET /api/library/mcp_source/{id}`: detail shape, and 404 for a source the
  caller cannot see.
- Membership routes refuse the kind with `unsupported_kind`.
- The web detail page renders for a member and 404s for a hidden source.
- CLI golden fixture for `library list` and `library show`.

### Named browse destinations

With `named_browse_destinations` on, `/library` narrows to files and apps and
the Capabilities kinds move to the Marketplace page. Every destination's
sections share one tab bucket, and Marketplace is the only destination whose
bucket is Capabilities, so `mcp_source` joins its sections. A connection is
registered by the organization, so its rows carry `trust_level: "org"` and
sit under Marketplace's Verified tab. The Marketplace lede still says "browse,
then add what you need", which is not true of a connection; whether
connections get their own destination is a question for the redesign, not
for this change.

### Coordination

- A Library redesign is in preparation, and PR #3073 records a usage
  baseline for it with a closed set of row kinds. Whichever of the two lands
  second adds `mcp_source` to that set. The section's placement is confirmed
  with the redesign's owner before this part goes ready.
- The desktop client renders the Library from the same wire contract. A row
  of an unknown kind with no membership action must not break it; the
  desktop's own detail sheet for this kind is a follow-up outside this
  change.

## Part 2: the builder conversation proposes connections

Starts after PR #3089 merges. It builds on what that PR adds: `connections`
on `POST`/`PUT /api/v1/agents`, the builder-owned `connection` scope rows in
`_sync_builder_scope`, and the page's `a.connections` state.

### Design

- `PATCHABLE` in `app/api/agent_builder.py` gains `connections`, a list of
  MCP source ids.
- Candidates are derived by the server, not sent by the page: the sources of
  `_visible_passthrough_tools(owner)`, each with its name, a capped list of
  tool names and whether any tool changes data. Plugin candidates stay
  page-sent because only the page knows its picker; MCP sources have a
  server-side source of truth, so the server uses it.
- `_context_sections` renders them under "Connections this owner can give
  the agent", in both the one-shot prompt and the engine session context.
- `_sanitize_patch` takes the candidate id set and silently drops any id
  outside it, as it does for knowledge. Both `builder_turn` and
  `builder_engine_reply` pass the server-derived set.
- `agent_builder_propose` names `connections` in its description and reports
  accepted ids under `accepted`, not `unverified`, because the server checked
  them. No new MCP tool: the builder session already carries a large tool
  surface, and a second tool would compete with the first.
- The page merges `patch.connections` into the draft the way it merges
  `patch.plugins`; the rows appear in Capabilities at once and are saved by
  the owner's Save.
- The `agent-builder` profile text tells the builder to add a connection
  when the owner describes acting in an external system, and, when no source
  matches, to say so and point at the admin instead of inventing an id. When
  the chosen source has tools that change data, the reply says that writes
  need an admin grant and that a personal connection runs on the owner's
  sign-in.

### Tests and verification

- Sanitizer: a reachable id survives, an unreachable or invented one is
  dropped, an empty list clears the axis, an absent key leaves it alone.
- Context: the candidate block lists only the owner's visible sources.
- `agent_builder_propose`: `connections` comes back under `accepted`.
- A live run on a real engine before the PR goes ready, because the
  builder's behaviour under its full tool surface is not something unit
  tests show. Two prompts: one naming a system that has a matching source
  (the tool call carries its id) and one naming a system that has none (no
  id is proposed and the reply says why).

## Out of scope, noted for PR #3089

After #3089 the builder has two places that edit the same connection scope:
the new rows in Capabilities and the older "Connections in scope" panel
inside Credentials. One of them should go. That belongs to #3089 or a direct
follow-up to it, not to this work.

## Delivery

Two pull requests.

1. This document plus Part 1.
2. Part 2, opened after #3089 is on `main`.
