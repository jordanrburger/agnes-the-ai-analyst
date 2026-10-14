# SharePoint document-level access, slice 6b: chat runtime — build plan

Issue #4183 (SharePoint document-level access, slice 6b: chat runtime), parent #3787, Linear TEAG-90. Programme plan:
`docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 6b*, §2, §2a. Design v7.1 (N3, N4 as
re-decided on 2026-10-12, N7). Scope as changed by the comment on #4183: no H2 hold; per-turn marks, delegation,
agent output file links (#3582) and two disclosures. E2E test plan v5. Built from `origin/main` at `70f7e7efdc`
(slices 1–3 merged); line numbers are from that commit.

**Goal.** Every chat turn carries a record of the SharePoint-origin files whose content reached the model in that
turn, written before the content reaches the model. Slice 6a reads it for agent memory and corporate memory signals;
delegation folds the delegate's record into the delegating turn. An agent owner and a bound Slack channel are told
which SharePoint collections an agent's scope reaches. Reads themselves do not change: they already run as the human
caller (slices 1 and 3).

**Alembic revision:** `0307_sharepoint_chat_marks` (down revision `0305_sp_binding_corpus_id` after merging main; renumbered from the pushed `0294`, repair in `migrations/renumbered/0294_sharepoint_chat_marks.json`): widens
`ck_sp_content_dependencies_record_kind` with `unknown`. Everything else rides on 0279's partial unique indexes (one
`none`/`legacy`/`unknown` row per subject, one row per subject and file).

## Decisions from sp-acl-impl-lead (2026-10-13), applied in the build

- (a) Document-mode refusal approved. A failed mark write, in any mode, makes the turn UNKNOWN for 6a: an explicit,
  sticky `unknown` row (no file id) that later successful writes never undo; if even that write fails, the turn's
  rows are deleted and later file writes for it are skipped (they require the turn's own `none`/`unknown` row). A
  request is refused (`503`) only when the turn cannot be made unknown either, and only in `document` mode.
- (b) The Boundaries panel gets one warning note listing policied tables and, in `document` mode, SharePoint
  collections. On the customer instance this restores a lost warning (a "change" row).
- (c) Graph evidence is read with the same `ReadScope` instance as the graph query; no `graph_pg.py` growth was
  needed.
- (d) Slack evidence by driving `_handle_mention` in-process against the local server, two personas, bound and
  unbound channel; no real Slack app.
- (e) S24 with a manual membership refresh (slice 5 not merged).
- (f) Stale "bound channel answers with the owner's access" text corrected for tables and SharePoint.

## The interface agreed with slice 6a (via sp-acl-impl-lead, 2026-10-13)

1. Subject `SubjectKind.CHAT_TURN`, subject id = `TurnRecord.turn_id` (= `chat_messages.turn_id`).
2. Every turn gets a record: a `none` row when the turn opens, then a `file` row `(corpus_file_id, sha256)` for each
   SharePoint-origin file the predicate admits into a tool result, written before the response leaves the server.
   Rows accumulate (`dependencies.add`); `record()` keeps replace semantics. Delegation adds the delegate's file rows
   to the delegating turn.
3. Slice 6a owns the read side (`dependencies.turn_files(turn_ids)`, session → turn ids).
4. Written in `collection` mode too, so chats from before the switch are not "unknown" after it.

## What the code looks like today

1. **No single funnel sees returned rows.** `ReadScope` (`src/sharepoint_access/scope.py:80`) only builds SQL
   relations. Each route that returns corpus-derived content is a separate return point (table in task 3).
2. **Session id is known on every sandbox request**: `request_chat_session_id(request, user)`
   (`app/auth/session_binding.py:14`) covers the solo `scope=chat` JWT, `agent_session` (`AgentPrincipal`) and
   `co_session` (`SessionPrincipal`). MCP foundation tools that call repositories directly get it through
   `_graph_caller` (`app/api/mcp/foundation_tools.py:1295`).
3. **Turn id from the session**: `read_turn(session_id)` (`app/chat/turn_context.py`) through coordination; the record
   is published in `ChatManager._open_turn` (`app/chat/manager.py:1877`, publish at :1917) and re-published with
   `ended_at` at close. `app/api/agent_memory.py:335` already uses it for `source_turn_id`.
4. **Delegation** (`manager.py:8323` `handle_delegation`) spawns child session B as the original caller, waits on a
   `HeadlessSink`, returns `sink.answer` to A's tool call.
5. **Disclosures**: `GET /api/v1/agents[/{id}]` carries `policied_tables` / `policied_tables_in_scope`
   (`app/api/agents_admin.py:344`, `:489`), printed by `agnes agent show` (`cli/commands/agent.py:283`). The Slack
   notice is `_notify_policied_scope` (`services/slack_bot/events.py:232`), posted on a fresh thread in a bound
   channel (:670). **The `/agents` Boundaries panel no longer renders `policied_tables`** (added in `f2f991e93b`,
   lost when the section moved to `js/components/agent_boundaries.js`); the builder's ingredient rows still carry
   `access_policy` (`app/services/agent_ingredients.py:128`). The CLI and docstring text still say a bound channel
   answers with the owner's slice, which N4 (v7.1) and `main` contradict.
6. **Agent output file links** (#3582, "TEAG-234: reach agent output files from any run"): minted only for the
   session's own user (`agent_runtime.py:2925` → `_owned_chat_session_or_404`; Slack delivery
   `app/chat/session_file_delivery.py:64` mints for the session owner); every download re-checks
   `session.user_email == owner.email`, active user, `CHAT` grant (`agent_runtime.py:3012-3040`). The session's user
   is the run's reader (solo, shared agent, Slack mention: the caller; schedule/trigger: the owner, N3). Covered by
   `tests/test_agent_session_files.py:499`, `:628`, `:643`.

## Tasks

### 1. Append to the store

- `src/repositories/sp_content_dependencies_pg.py`: `add(subject_kind, subject_id, files)`: one `INSERT … ON CONFLICT
  DO NOTHING` (both partial indexes); empty `files` inserts the `none` row. `record()` unchanged.
- `src/sharepoint_access/dependencies.py`: `add(kind, subject_id, files)` and `file_rows(kind, ids)` (file rows only,
  for delegation and for propagating digest/memory records).

### 2. One collaborator for the manager: `app/chat/turn_record.py`

`ChatTurnRecord` owns every turn-record write the chat runtime makes, so `app/chat/manager.py` (11.4k lines) gets
three one-line calls and no `use_pg()` or mode check:

- `on_spawn(live, delivered)`: keeps, in one opaque field on `LiveSession`, the `file` rows of the content the server
  pushed into the sandbox (corporate memory rule files, agent memory notebook; table below).
- `on_open(live)`: called in `_open_turn` (`manager.py:1877`) after `publish_turn`; writes the `none` row plus the
  pushed-content rows, on Postgres only, off the event loop; a failure logs and the turn goes on (no record =
  unknown, 6a fails closed). Every turn (web, Slack, API, schedule, trigger, delegation child) opens there; checked
  during build against every `live.turn_id =` assignment (:4241, :4975, :5213, :6505, :7557).
- `fold_child(parent_live, child_session_id)`: delegation (task 4).
- Raises one `TurnMarksUnavailable`; each surface translates it once (HTTP 503, delegation `degraded`).

### 3. Marks where content is returned: a request-scoped collector

New module `src/sharepoint_access/turn_marks.py`:

- **Collector.** A pure ASGI middleware opens a `ContextVar` collector only when the request carries a chat session
  (`request_chat_session_id`); otherwise every note is a no-op. Routes and shared helpers call
  `turn_marks.note_files(ids)` / `note_subjects(kind, ids)`: no request, principal or error handling at the call
  site. **Flush** once, after the endpoint produced its response and before the response is sent (not a FastAPI
  `yield` dependency: its exit runs after sending in the pinned FastAPI range): filter the ids to
  `sp_origin='sharepoint'` with their `sha256` (new `sharepoint_file_hashes(ids)` in `scope.py`, the module allowed
  to read `corpus_files`), resolve the open turn with `read_turn(session_id)` (`is_open() is True`), one
  `dependencies.add`. Precedent: `src/audit_context.py`, `EnforcementSnapshotMiddleware`. MCP graph tools that call
  repositories directly open and flush the same collector in their wrapper (`_graph_caller`,
  `foundation_tools.py:1295`), so those five tools gain no lines.
- **Notes inside shared helpers first**, per-route only where a path bypasses them: `ReadScope` gets
  `note_returned(ids)` used by `_readable_file_or_404` (preview, raw, publish), `collection_detail_payload`, the
  knowledge-search result builder and the file list; memory items and digests note their subject ids (their `file`
  rows are copied into the turn; `legacy`/`none` add nothing, N8).
- **Graph answers without claim rows**: the SharePoint claims behind the returned facts and edges are read with the
  SAME `ReadScope` instance the graph query used (`readable_sets` is a `cached_property`, so the predicate cannot
  disagree with the query within the request, which matters for S24). If that cannot be done without `graph_pg.py`
  growing, I take the line growth in `graph_pg.py` over a second predicate evaluation and say so in the PR (the
  frozen-growth guard needs an allow entry; tell the lead first).
- **Mode policy lives in the flush only.** `collection` mode: any failure (unresolvable turn, DB error) is logged,
  never raised; reads are exactly today's. `document` mode: `TurnMarksUnavailable` → `503 turn_marks_unavailable`
  (content without a mark would make derived memory readable by everyone). New refusal; flagged for the lead.

Return points the notes cover (all reachable with a chat token):

| Surface | File:line | Ids |
|---|---|---|
| `GET /api/knowledge/search` (MCP `knowledge_search`) | `app/api/knowledge_search.py:483` | chunk `file_id`; memory hits → `note_subjects(MEMORY_REVISION)` |
| `GET /api/collections/search` | `app/api/collections.py:625` | `file_id` |
| `GET /api/collections/{id}` (+ Library detail) | `collections.py:651/680` (`collection_detail_payload`) | `files[].id` (names) |
| `GET /api/collections/{id}/files` | `collections.py:2097` | `id` |
| preview / raw / publish | `collections.py:2547` `_readable_file_or_404` (one call) | `file_id` |
| `GET /api/library`, `/api/library/{kind}/{id}` | `app/api/library.py:246`, `:438` | single-file card ids; detail via the collection payload |
| `POST /api/graph/search`, `/neighbors`, `/edges`, `GET /api/graph/{sid}/claims`, `/facets` | `app/api/graph.py:255/295/346/392/170` | `claims[].corpus_file_id` when present, else the claims behind returned facts/edges (same scope) |
| MCP `graph_*` (direct repo calls) | `foundation_tools.py:3891/4053/4151/4202/3974` | same, session through `_graph_caller` |
| `GET /api/knowledge/digests[/{id}/content]` | `knowledge_search.py:608/652` | `note_subjects(DIGEST_VERSION)` |
| memory bundle, domain view, received | `app/api/memory.py:114/163`, `app/api/stack_views.py:391`, `app/api/memory_received.py:109` | `note_subjects(MEMORY_REVISION)` |
| stack artefact add | `app/api/stack.py:426` | first file id |

Content the server pushes into the sandbox without a tool call (found by the Gemini review):

| Content | Where | Mark |
|---|---|---|
| Corporate memory rule files `.claude/rules/km_*.md` | `manager.py:3826-3873`, `:4199` (`app/chat/memory_rules.py`) | the delivered items' `file` rows are kept on the `LiveSession` at spawn and added to every turn at `_open_turn` |
| Agent memory notebook | `app/chat/agent_profile.py:1208` `materialize_memories` (called `manager.py:4185`) | same: the materialized notes' `AGENT_MEMORY` file rows, kept on the session, added at each turn open |
| Another session's output file | MCP `agent_session_file_download` (`foundation_tools.py:7743`), `GET /api/v1/sessions/{id}/files/download` | the source session's turns' `file` rows (through slice 6a's session → turn ids lookup), added to the reading turn when the source is a different session |

Restore context (`manager.py:5241`) carries the session's own earlier turns, which N7 leaves unfiltered; it adds no
new file to the session that its earlier turns did not already record, so nothing is marked again.

Not marked, on purpose: browser-only pages and `GET /api/chat/citation` (no chat token reaches them; a link the
answer already contains changes nothing in the turn), admin-only routes (`require_admin` refuses agent/co-session
principals; an admin's own chat token reads with bypass only on `surface=all`, which a chat token never is),
collection-level counts.

### 4. Delegation

`handle_delegation` (`manager.py:8323`): after the child answers and before the result returns to A's tool call,
`ChatTurnRecord.fold_child` copies the `file` rows of every turn of the child session (slice 6a's session → turn ids lookup, not only the last
turn) into A's open turn (`live.turn_id`). In
`document` mode a child turn with no record answers `degraded`, reason `sp_marks_unavailable`, with no answer text
(fail closed, same reason as task 3). Turn attribution: turns of one session run one at a time (a message delivered
behind a running turn opens its turn only when that turn ends), so a tool call resolves to its own turn; a call that
lands after its turn closed (`is_open()` false) is not consumed by the model, and in `document` mode it answers 503.

### 5. Disclosures (only when `sp_enforced_now()`; `collection` mode output is byte-identical)

- Helper `sharepoint_collections_in_reach(collection_ids) -> [{id, name}]` (collections holding at least one
  SharePoint-origin file) in `src/repositories/sp_origin_pg.py` (allowed reader). It returns `[]` unless
  `sp_enforced_now()`, so callers hold no mode check; the API omits the field when empty.
- `app/api/agents_admin.py`: `sharepoint_collections` / `sharepoint_collections_in_scope` next to `policied_tables`,
  same owner/admin-only rule, from `resolve_agent_authority(agent_id)[collection]`. OpenAPI snapshot updated.
- `cli/commands/agent.py::_print_policy_disclosure`: also prints the collections; text framed for schedules, "run
  now" and triggers (they run as the owner, N3); the stale bound-channel sentence is corrected (both sources).
- `services/slack_bot/events.py::_notify_policied_scope`: names SharePoint collections next to policied tables,
  same sentence ("each answer uses the access of the person who asked, and everyone in this channel can read it").
- **Boundaries panel: deviation, needs a decision.** The panel shows no policied tables today. Options: (a) API + CLI
  only (the plan's "panel" clause is then moot); (b) one `ag-note--warn` in `agent_boundaries.js` listing policied
  tables and SharePoint collections from the existing API fields (Jinja page, no new pattern). Recommendation: (b),
  small, and the web is where most owners build agents.

### 6. Agent output file links (#3582)

No code change: the link's identity is the session's user, who is the run's reader in every path (finding 6), and
the existing tests pin minting and use. The PR states the check; the e2e evidence includes a link minted in a
`p-none` session over a `B/` canary request (output holds nothing from `B/`).

### 7. Docs, changelog, guards

- `changelog.d/sharepoint-acl-chat-runtime.md` (Added: disclosures; Internal: per-turn marks).
- `app/user_docs/agents.md` (the warning names SharePoint collections), `docs/table-access-policies.md` (*Shared
  agents* text: bound channel = mentioner), the design §4 rows stay as they are.
- `scripts/syncmap_read_guards.py`: none needed (new readers sit in allowed modules).
- C4: no new component (a module under an existing component).

## Tests (CLAUDE.md exceptions)

- `tests/db_pg/test_sp_content_dependencies_pg.py` (extend): `add` accumulates and keeps one `none` row (exception
  3, atomic append semantics).
- One test (exception 2, security): a chat-token request to knowledge search that returns a SharePoint chunk writes
  the file row on the open turn before returning, and in `document` mode answers 503 when no turn resolves.
- One test (exception 2): delegation folds the child's file rows into the parent turn.
- Disclosure: extend `tests/test_agents_management_api_policy_disclosure.py` with one SharePoint case (basic coverage
  of the new field) and assert the field is absent in `collection` mode.

## Customer instance impact

- **Change:** marks are written in `collection` mode: one `none` row per turn (at turn open) plus one row per
  SharePoint file returned to a chat tool, and one extra indexed `corpus_files` lookup per content-returning chat
  request. Row size and per-turn write time are measured during the build and reported (target: < 2 ms per turn
  open, < 5 ms per marked response, about 150 bytes per row).
- **No change:** reads, Slack posting, disclosures (document mode only), file links.

## End-to-end check (done-when)

Local instance from this branch, own DB and data dir, mirror-a fixture walked (slice 2), `read_model = document`.
Evidence posted on the PR:

- **S02** (`p-none`, chat): answer has nothing from `B/`; tool trace shows no `B/` claim; the turn's rows name no `B/`
  file.
- **S09** (shared agent of `p-full`, run by `p-none`): as S02.
- **S20 (v5)**: two personas mention the bot in an unbound and a bound channel; each answer from its own access, no
  hold; a new thread in the bound channel gets the notice naming the SharePoint collection. **Question:** the local
  instance has no Slack app (placeholders in `.env`). Options: a real Slack test app + tunnel, or driving
  `services/slack_bot/events._handle_mention` in-process against the local server with the Slack sender captured.
  The second needs no workspace and exercises the same handler; I propose it unless a test app exists.
- **S24**: `p-full` asks, is removed from `e2e-G-proj`, continues; new tool calls return no `B/`. Slice 5 (freshness)
  is not merged, so the membership refresh is triggered by hand (re-walk / membership snapshot job) and the PR says
  so.
- **F04**: `p-none` runs agent A, which delegates to `p-full`'s shared agent B; B's answer has nothing from `B/`; A's
  turn rows equal A's own plus B's (no `B/`).
- **F11**: schedule and trigger of `p-none`'s and `p-full`'s agents; only `p-full`'s answer from `B/`; trigger sender
  gets only a `run_id`.
- Two personas mentioning in the same bound channel: each gets only their own SharePoint content.
- `scripts/leak_matrix.py` persona results (SharePoint profile) against the fixture.
- Timings: per-turn `none` write, per-marked-response overhead, both modes.
