# Next actions ↔ corporate memory: the follow-up loop

**Status:** design, approved in conversation 2026-09-16 (whole loop).
**Scope:** web chat only. Slack, Telegram, CLI and the agent API strip or
return the `next_actions` trailer untouched and are not changed here.

## Problem

Under every web-chat answer the model writes a fenced `next_actions` block
with two follow-up prompts; `chat.js` lifts it out and renders the lines as
one-click chips ("Suggested actions"). Today those chips and corporate memory
are two systems that never meet:

- **The chips are the model's guess from the conversation alone.** The chat
  sandbox receives no corporate memory at spawn — the "Corporate Memory"
  section of the workspace prompt is rendered only for analyst laptops
  (`{% if not is_sandbox %}` in `config/claude_md_template.txt`), and the
  `.claude/rules/km_*.md` files are written by `agnes pull`, which never runs
  in a sandbox. The only path from a chat turn to memory is the
  `knowledge_search` tool, when the model happens to call it.
- **A click is invisible.** A chip pre-fills the composer and stops (the
  never-autosend rule, `tests/test_chat_next_actions_never_autosend.py`). The
  message the reader then sends is a plain `user` row, indistinguishable from
  a typed one. Nothing records that a suggestion was offered, taken, or
  edited first — so "are the chips any good" has no answer, and neither
  would "did this change make them better".
- **Memory has no way to say what to do next.** A knowledge item is a fact
  ("the `orders` table has a 3-day settlement lag"). The organisation's
  *workflow* knowledge — after revenue by country, people check margin by
  country — has no slot, no author and no consumer.

The landing page solved the same problem for the *first* question with
authored `example_questions` on data packages and a hard rule: never offer a
prompt the reader cannot complete (`docs/superpowers/specs/2026-09-11-chat-
landing-design.md`). Its resolver already declares a `memory_domain` starter
kind with a `knowledge_search` requirement — a placeholder, because "neither
[collection nor memory domain] carries authored questions"
(`app/web/router.py::CHAT_STARTER_REQUIREMENTS`). This design gives memory
that authored surface and closes the loop around it.

## Goal

One loop, three thin slices, each shippable and measurable on its own:

```
 model writes 2 chips ──► reader sends one (via chip) ──► chat.next_action.accept
         ▲                                                         │
         │                                        next-action-mining (worker, daily):
         │                                        count accepted text per cited source
         ▼                                                         ▼
 a third chip "from memory" ◄── admin approves ◄── pending knowledge item + follow_ups
```

1. **Signal.** Every suggestion the reader sends becomes a usage event that
   says which suggestion, under which turn, whether it was edited, and whether
   the model or memory wrote it. One admin read reports offered / accepted /
   edited per source.
2. **Serve.** A knowledge item can carry *follow-ups*: short prompts that
   apply to named catalog refs (`table:`, `metric:`, `glossary:`, `document:`
   — the `sources` vocabulary). After a turn whose `sources` block cites one
   of those refs, the web chat offers at most one such follow-up as a third
   chip with a provenance badge. Deterministic, RBAC-filtered, no LLM, no
   change to the streamed trailer.
3. **Mine.** A daily worker job counts accepted, unedited suggestions per
   cited ref. A suggestion that three different readers took after answers
   over the same ref is proposed — as a *pending* knowledge item with those
   follow-ups attached — into the existing review queue. An admin approves it
   and slice 2 starts serving it.

The number that proves the loop works is the acceptance rate per source
(accepted ÷ offered), which slice 1 makes measurable for the first time and
slice 2 lets you compare between the model's chips and memory's.

## Non-goals

- **Memory in the sandbox context.** Materialising the caller's bundle into
  the chat sandbox (the `km_*.md` files the CLI writes) would make the whole
  answer memory-aware. It is the knowledge-flywheel Phase 1 decision, it pays
  tokens on every turn, its effect on chips is unmeasurable (see the A/B note
  above `_NEXT_ACTIONS_CONTRACT` in `app/chat/runner.py`), and fleet memory is
  thin. Not touched; nothing here depends on it.
- **Changing the prompt contract.** `_NEXT_ACTIONS_CONTRACT` and the
  "Offer the next step" template section are unchanged. The trailer's word
  cap is load-bearing (hidden tail latency) and the runner's own comment
  forbids unmeasured prompt claims.
- **LLM-generated or LLM-ranked suggestions.** The landing spec rejected
  them for naming data that does not exist; the same reasoning holds here.
- **Landing-page starters from memory.** The `memory_domain` placeholder
  kind is the natural consumer of the same `follow_ups` field, but the
  landing resolver is a large, separately-tested surface. Deferred (§12).
- **Auto-publishing mined knowledge.** The flywheel review decided the human
  gate stays; mined items are always `pending`, whatever
  `corporate_memory.approval_mode` says (§7).
- **Configuration knobs.** Thresholds, windows and caps are code constants.
  No new `instance.yaml` key. The mining job accepts a payload override for a
  manual enqueue (§7), which is an operator parameter, not a knob.

## 1. Slice 1 — the accept signal

### 1.1 Client (`app/web/static/js/chat.js`)

- `renderNextActions` keeps its contract (build chips, pre-fill on click,
  never submit) and additionally remembers, per chip, where the text came
  from: `{text, source: "model"|"memory", item_id?, turn_id}`. `source` and
  `item_id` ride on the button's `dataset`; `turn_id` is the enclosing
  article's `dataset.turnId` (already stamped for the feedback thumbs).
- A click records that seed in module state (`_composerSeed`) alongside the
  pre-fill. The seed is cleared when the composer becomes empty — a reader who
  clears the box and types something fresh is not "editing a suggestion" —
  and on send.
- On send (`submitUserMessage`), the seed is taken before the composer is
  cleared but recorded only once the `user_msg` frame has actually gone out —
  an onboarding takeover, a runner that never becomes ready or a dropped
  socket ends the submit without a send, and a message that never left is
  not an accept. If the seed carries a `turn_id`, the client fires and forgets
  `POST /api/chat/sessions/{chat_id}/next-actions/accept` with
  `{turn_id, text: seed.text, source, item_id, edited}` where
  `edited = sentText.trim() !== seed.text.trim()`. **The sent text never
  leaves the client through this path** — only the boolean. A failed POST is
  silent (`api()` errors caught; no toast — telemetry must never interrupt a
  send). Then the seed is cleared.
- A chip without a `turn_id` (a DuckDB-backed instance, or a synthetic row)
  records nothing, the same way it gets no feedback thumbs.

### 1.2 Endpoint: `POST /api/chat/sessions/{chat_id}/next-actions/accept`

Sibling of `POST /sessions/{chat_id}/feedback` in `app/api/chat.py` and
gated the same way: `require_chat_access`, restricted principals rejected,
owner or live participant (404 otherwise, never 403), `repo.has_turn(chat_id,
turn_id)` or 404. Body:

| field | type | rule |
|---|---|---|
| `turn_id` | str | required; must be a turn of this session |
| `text` | str | required, 1–200 chars, trimmed |
| `source` | `"model"` \| `"memory"` | required |
| `item_id` | str \| null | required when `source == "memory"` |
| `edited` | bool | required |

**The text is verified against what the turn actually offered.** The server
loads the turn's assistant message, extracts its `next_actions` lines
(`app/chat/next_actions.py::extract_next_actions`, the server twin of
`chat.js::extractNextActions`, added by this design) and, for `source ==
"memory"`, recomputes the memory follow-up for the turn (§2.4). A `text` that
matches neither, after the same normalisation the mining job uses (§7.2), is
`400 next_action_unknown`. This is what keeps the mining input honest: a
client cannot submit an arbitrary sentence as a "popular follow-up".

The match is up to normalisation; what is **recorded** is the offered chip's own
text, never the client's spelling — the mining job later serves the most
frequent spelling verbatim, so a client must not be able to pick it. On
success the handler emits one usage event and returns `{"recorded": true}`:

```
event_type = "chat.next_action.accept"
user_id / username = the caller
props = {session_id, turn_id, text, source, item_id, edited, surface: "web"}
```

via `usage_repo().emit_server_event` — the same sink `chat.message` uses
(`app/chat/manager.py::emit_chat_message_event`), so it is recorded on both
app-state backends and pruned by the existing `retention.usage_events_days`.
Not audited: telemetry, no security value — posture `"exempt:noise"`. No
consent gate: an accept is the same class of product telemetry as
`chat.message`, and the recorded text is the model's (or memory's), never the
reader's.

### 1.3 Offered

Model chips offered need no new write: the fenced block is persisted in
`chat_messages.content` (the client re-extracts it on every history reload),
so "offered" is derived by parsing assistant rows of **web** sessions in the
window — a Slack or API answer carries the trailer too, but nobody can accept
it there. Memory chips are computed on read (§2.4) and would otherwise be
invisible, so the serve endpoint emits `chat.next_action.offer` with `props =
{session_id, turn_id, text, source: "memory", item_id}` — idempotently per
(reader, session, turn, item), so a history reload is not a second
impression.

### 1.4 The read: `GET /api/admin/telemetry/next-actions?window=7d|30d|all`

Admin-only, sibling of `chat-cost` in `app/api/admin_usage.py`; read posture
`usage.next_actions` (cataloged, like `usage.chat_cost`). Returns:

```json
{
  "window": "7d",
  "offered": {"model": 412, "memory": 37},
  "accepted": {"model": 61, "memory": 9},
  "edited":   {"model": 14, "memory": 1},
  "acceptance_rate": {"model": 0.148, "memory": 0.243},
  "top_accepted": [{"text": "...", "source": "model", "users": 5, "count": 9}],
  "notes": ["offered.model is derived from persisted answers; ..."]
}
```

`offered.model` = number of `- ` lines inside `next_actions` blocks of
assistant messages of web sessions created in the window; `offered.memory` =
count of `chat.next_action.offer` events; accepted/edited from
`chat.next_action.accept`. Events are read through a keyset cursor over the
whole window (`src/usage_events.py`), capped at 200 000 with a note when the
cap was hit — never the oldest page alone.
Raises `RequiresPostgresBackend` (typed 501) on a DuckDB instance: `turn_id`
is a Postgres-only column, so no accept event can exist there and a row of
zeros would be a lie.

CLI: `agnes admin usage next-actions [--window] [--json]` in
`cli/commands/admin_usage.py`, mirroring `chat-cost`. No MCP tool, with
the same `_EXEMPT` reasoning `chat-cost` carries in
`tests/test_documentation_api_triple_surface.py`: admin-only telemetry is
not an analyst surface.

## 2. Slice 2 — a follow-up from memory

### 2.1 Data model: `knowledge_item_follow_ups` (Postgres-only)

A knowledge item owns zero or more follow-ups. A separate table rather than a
JSON column on `knowledge_items`, because `knowledge_items` is a frozen
DuckDB↔Postgres pair under the A3 ratchet and a new column there would need
a DuckDB schema step; a new table with its own Postgres-only repository does
not touch the pair at all.

| column | type | notes |
|---|---|---|
| `id` | VARCHAR PK | uuid4 (an `id` PK keeps the DuckDB→PG migrator's default) |
| `item_id` | VARCHAR NOT NULL, FK `knowledge_items.id` ON DELETE CASCADE | |
| `position` | INTEGER NOT NULL | display order; UNIQUE `(item_id, position)` |
| `text` | TEXT NOT NULL | the prompt, 1–200 chars, a sentence the reader could send verbatim |
| `applies_to` | JSONB NOT NULL | list of typed refs, e.g. `["table:fin_revenue", "metric:revenue/mrr"]`; may be empty (authored but never auto-offered) |
| `source` | VARCHAR NOT NULL DEFAULT `'authored'` | `authored` \| `mined` |
| `evidence` | JSONB NULL | mined only: `{"users": 5, "count": 9, "window_days": 90, "last_seen": "..."}` |
| `created_by` | VARCHAR NULL | email for authored rows, NULL for mined |
| `created_at` / `updated_at` | TIMESTAMPTZ NOT NULL | server defaults, mirrored exactly in the ORM model |

Indexes: `(item_id)`, and a GIN index on `applies_to` for the `?|` overlap
query. Migration `0123_knowledge_item_follow_ups` (idempotent "create if
absent", like `0122`), ORM class in `src/models/knowledge.py`, id appended
to `migrations/shipped_revision_ids.txt`.

Repository `src/repositories/knowledge_follow_ups_pg.py`
(`KnowledgeFollowUpsPgRepository`), registered Postgres-only in
`src/repositories._REGISTRY` as `knowledge_follow_ups_repo`:

- `list_for_items(item_ids) -> dict[str, list[dict]]` — bulk, for list views.
- `replace_for_item(item_id, follow_ups, *, created_by, source="authored")`
  — replace-all, positions from list order (the same semantics `domain_ids`
  has on the item PATCH).
- `match(refs, *, user_groups, granted_domains, limit) -> list[dict]` — the
  serving query (§2.4).

Typed refs use exactly the `sources` block vocabulary and its verifiable
kinds (`app/chat/sources.py::VERIFIABLE_KINDS`): `table:<registry id>`,
`metric:<metric id>`, `glossary:<term>`, `document:<filename or subject
id>`. Validation rejects any other prefix.

### 2.2 Authoring

- `PATCH /api/memory/admin/{item_id}` accepts `follow_ups: list[{text,
  applies_to}]` (replace-all, `[]` clears; `None` leaves untouched), validated
  with the same shape and caps as data-package `example_questions`
  (`EXAMPLE_QUESTIONS_MAX_COUNT` = 12 entries, `EXAMPLE_QUESTION_MAX_CHARS`
  = 200 each) plus the typed-ref rule. Supplying `follow_ups` on a DuckDB-backed instance
  is the typed 501 (the repo factory raises before any write).
- `GET /api/memory` and `GET /api/memory/admin/pending` rows carry
  `follow_ups` (bulk read, never per row); a mined row's `evidence` counts
  ride only for privileged viewers and on the review queue. The public-facing list
  (`/corporate-memory`) shows them as read-only lines under the item.
- The admin item-edit modal (`admin_corporate_memory.html`) gains a
  **Follow-ups** field: one per line, `<prompt> @ <ref>, <ref>` — e.g.
  `Compare margin by country @ table:fin_revenue, table:fin_margin`. Parsed
  client-side into the JSON list; an unparseable line is reported before the
  request, as the package builder does for a long paste. The review card for
  a `chat_follow_up` item shows the follow-ups with their evidence counts.
- `agnes admin memory edit` (`cli/commands/memory_admin.py`) accepts the
  same field as a repeatable `--follow-up "<prompt> @ <ref>, <ref>"` option
  (`--clear-follow-ups` sends `[]`), parsed with the same line grammar as the
  modal and sent through the same PATCH. No MCP surface, as for the rest of
  the item PATCH.

### 2.3 Offerability — the same rule the landing keeps

A follow-up is offered under a turn only when all of the following hold:

1. **It applies.** At least one of its `applies_to` refs is a claim in the
   turn's `sources` block (`kind:ref` equality after the block's own
   normalisation, `app/chat/sources.py`). An answer with no block, or with
   only `assumption:` lines, offers nothing.
2. **The item is served.** Its owning item is `approved` or required, **not
   withdrawn** (`revoked`/`rejected` — the bundle's own `WITHDRAWN_STATUSES`,
   which a revoke leaves `is_required` on), not personal, and visible to the
   caller under exactly the bundle's predicate:
   audience `NULL`/`all`/one of the caller's `group:` tokens, or an item in
   a memory domain the caller is granted (`knowledge_pg.list_items`'
   visibility clause; grants resolved by
   `app/api/knowledge_search.py::_resolve_knowledge_grants`). A restricted
   principal never gets admin god-mode. When the session belongs to an agent
   with `memory_mode == "selected"`, the granted-domain set is intersected
   with the agent's **own resolved authority**
   (`src/agent_scope_intersection.py::resolve_agent_authority`, every scope
   row checked against its granter — the same seam a live agent turn
   enforces, so a shared agent's reach is the agent's, not the caller's);
   a scope read that fails, or a deleted agent, offers nothing (fail closed —
   a wrong suggestion is worse than none).
3. **It can be completed.** Every `table:` ref in the follow-up's own
   `applies_to` is a table the caller can query right now —
   `_chat_queryable_tables` (stack membership + connection readiness),
   extracted from `app/web/router.py` into `app/services/chat_reach.py` so
   both surfaces call one function. `None` from that helper ("could not
   tell") gates nothing, as on the landing.
4. **It is not a repeat.** A follow-up whose normalised text equals one of
   the model's own chips for the turn is dropped — the reader already has it.

Ranking among survivors: item confidence desc, number of overlapping refs
desc, item `updated_at` desc, walked in pages of ten (at most fifty rows)
until one survivor is found — the repository cannot know the caller's reach
or the model's chips, so a page of rejected leaders must not hide an
eligible lower-ranked prompt. At most one is returned. (`chat.js` caps chips
at three: the model's two plus this one.)

### 2.4 Endpoint: `GET /api/chat/sessions/{chat_id}/next-actions/memory?turn_id=`

Gated like the history route (`require_chat_access`; owner or live
participant; the turn must belong to the session). Loads the turn's
assistant message, computes the claims with `sources.parse_claims`
(verification is not needed for matching — a cited table is a cited table
whether or not a tool touched it), applies §2.3, emits
`chat.next_action.offer` when it returns something, and answers:

```json
{"follow_ups": [{"text": "Compare margin by country",
                 "item_id": "km_…", "item_title": "…",
                 "domains": ["Finance"]}]}
```

Empty list when nothing qualifies. The repository is resolved as a FastAPI
dependency (the feedback route's pattern), so a DuckDB instance answers the
typed 501 before any work. Read posture `"exempt:ui_support"`. Not cached:
memory changes between turns, and recomputing on a history reload is the
feature (a newly approved follow-up appears under yesterday's answer, which
is right — the chips are about what to do *now*).

### 2.5 Client rendering

After `finalizeAssistantMessage` renders the model's chips, and after a
history reload marks the latest assistant article, the client calls the
endpoint for that article's `turn_id` and, on a non-empty answer, re-renders
the row with the memory follow-up appended as a third chip — same
`.rdb-action` component, plus a small badge carrying the item's domain
names (`Finance memory`) or `memory` when the item has no domain, and an
`aria-label` that says the same. Model chips stay first; the badge is the
only difference. Any failure (network, 4xx, 501) is silent: a suggestion
that could not be fetched was never promised. Clicking it seeds the composer
with `source: "memory"` and the `item_id` (§1.1).

## 3. Slice 3 — the mining job

### 3.1 Registration and schedule

`app/worker/kinds_next_action_mining.py::run_next_action_mining(payload)`,
registered in `app/worker/kinds.py` as kind `next-action-mining` (LIGHT lane,
same lease/retry as `session-facets`). Registered unconditionally; the
handler returns `{"skipped": "requires_postgres"}` on a DuckDB instance.
`services/scheduler/__main__.py` adds an enqueue row `next-action-mining`
(body `{"kind": "next-action-mining", "idempotency_key":
"next-action-mining"}`) only when `use_pg()`, on the
`SCHEDULER_NEXT_ACTION_MINING_INTERVAL` cadence (default 24 h — the same
env-override convention as `SCHEDULER_SESSION_FACETS_INTERVAL`; not an
`instance.yaml` key). The job is deterministic and makes no LLM call, so it
is on wherever it can run; there is nothing to opt into.

### 3.2 Algorithm

Constants in the module: `WINDOW_DAYS = 90`, `MIN_DISTINCT_USERS = 3`,
`MAX_FOLLOW_UPS_PER_ITEM = 5`, `TEXT_MAX_CHARS = 200`. A manual enqueue may
pass `{"min_distinct_users": N}` in the payload to lower the bar on a small
instance (the value is echoed in the job result and stored in each row's
`evidence`, so a proposal always says what bar it cleared).

1. Read every `chat.next_action.accept` event in the window with
   `edited == false`. Edited accepts are excluded from mining entirely: the
   reader changed the sentence, so the chip's text is not what they asked,
   and the sentence they did send is theirs — never mined.
2. For each event, load the assistant message for `(session_id, turn_id)`
   and parse its `sources` claims. For every verifiable claim, count the
   pair `(typed ref, normalised text)` with the accepting `user_id` added to
   its user set, and remember the most frequent raw spelling for display.
   Accepts of memory-sourced chips count too — they are evidence the
   follow-up is used, and the proposal it lands in is the same.
3. For each ref, the candidates are texts with at least
   `MIN_DISTINCT_USERS` distinct users, ordered by users desc, count desc,
   capped at `MAX_FOLLOW_UPS_PER_ITEM`. A ref with no candidate produces
   nothing.
4. For each ref with candidates, upsert **one** knowledge item with id
   `"km_" + sha1("next-action:" + ref).hexdigest()[:12]` (conforms to the
   `km_<12 hex>` shape):
   - **absent** → `knowledge_repo().create(...)` with `title = "Follow-ups
     readers take after <kind> <ref>"`, `content` = a markdown list of the
     candidates with their user and accept counts, `category = "workflow"`,
     `tags = ["next-actions"]`, `entities = [ref]`, `source_type =
     "chat_follow_up"`, `source_ref = "next-action-mining:<ref>"`,
     `status = "pending"`, `confidence = compute_confidence("chat_follow_up")`,
     `audience = NULL`, `is_personal = False`, `source_user = None`; then
     `knowledge_follow_ups_repo().replace_for_item(...)` with the candidates
     (`applies_to = [ref]`, `source = "mined"`, `evidence` per row).
   - **present and `pending`** → update `content` and replace the follow-ups
     (counts refresh, new candidates join, dropped ones leave).
   - **present in any other status** → untouched. An approved item is the
     admin's now (their edits must not be overwritten); a rejected one stays
     rejected. To re-propose, delete the item.
5. Return `{scanned_events, refs_with_candidates, created, updated, skipped}`
   as the job result.

No watermark: the window is re-scanned on every run and the upsert is
idempotent by construction, which is simpler than a keyset walk and correct
under retention pruning.

Text normalisation (shared by §1.2, §2.3 and here, one helper in
`app/chat/next_actions.py`): NFKC, casefold, strip everything that is not a
letter, digit or space, collapse whitespace, trim.

### 3.3 Governance

- `services/corporate_memory/confidence.py` gains the base
  `("chat_follow_up", None): 0.50` (the `session_transcript` level — observed
  behaviour, unconfirmed) and the decay floor default `0.0`; the config
  override table documents the new key.
- Status is always `pending`, bypassing `resolve_initial_status`. A habit is
  not a fact; `auto_publish` and `threshold` are for facts an admin chose to
  trust by source, and the flywheel review pinned the human gate for anything
  the machine derives from behaviour.
- The item carries no user (`source_user` NULL, `contributors` empty). The
  usage events behind it carry `user_id` like every usage event; the
  proposal is aggregate only.
- Audience is `NULL` at creation, so an approved proposal is visible to
  everyone the way any audience-less item is; the admin sets an audience or a
  domain at approval (`AdminActionRequest.audience`, `PatchItemRequest.
  domain_ids`) exactly as for collector items.
- The review UI's source-type labels gain `chat_follow_up → "Chat
  follow-ups"`; the source-type filter and the stats tree group it like the
  others.

## 4. Security and privacy

- **No reader text leaves the client through this loop.** The accept event
  carries the chip's text (model- or memory-written) and a boolean; the
  mining job excludes edited accepts; the served follow-up text is admin- or
  mining-authored and rendered through `textContent`.
- **The mining input is server-verified** (§1.2): a text that the turn did not
  offer is rejected at accept time and the recorded text is the chip's own,
  so poisoning the review queue requires the model itself to have written
  the sentence, three different readers to have sent it, and an admin to
  approve it; a client cannot even choose the spelling that gets served.
- **RBAC by construction.** A follow-up is served only through the bundle's
  visibility predicate plus the caller's query reach (§2.3); an agent session
  is additionally narrowed to the agent's memory scope. Failing any read
  offers nothing.
- **Session boundaries** as for feedback: turn ownership is checked against
  the session in the path; a `turn_id` from another session is a 404.
- **Untrusted input on the server:** `text` length-capped and normalised;
  `applies_to` validated against the closed kind vocabulary; JSONB bound via
  `CAST(:x AS JSONB)`; identifiers never interpolated.

## 5. Backend discipline and cross-cutting conventions

Per the `CONTRIBUTING.md` sync-map:

- New repo → `knowledge_follow_ups_pg.py` only, `PG`-only `_REGISTRY` entry
  and factory; the three static ratchet tests pass by construction.
- New schema → Alembic `0123` + ORM model + `shipped_revision_ids.txt`;
  `SCHEMA_VERSION` untouched; `tests/db_pg/test_alembic_roundtrip.py` drift
  check honoured (server defaults mirrored).
- New callsites read through `*_repo()` factories only.
- New `/api/*` routes: `tests/db_pg/test_endpoints_smoke.py` `COVERED_ROUTES`
  entries with `seeded_app_both` tests (DuckDB asserts the typed 501 where
  the route is PG-only); triple-surface and api-docs treatment mirrors the
  nearest sibling (`feedback` for the two chat routes, `chat-cost` for the
  telemetry route, the item PATCH for authoring); posture declared for every
  route (`POST …/accept` → `exempt:noise`, `GET …/memory` →
  `exempt:ui_support`, `GET /api/admin/telemetry/next-actions` →
  `usage.next_actions` with a `CATALOG` entry).
- New usage event types are strings on `usage_events` like `chat.message`;
  documented in `docs/observability.md` next to it.
- Web-guide skill: no page is added or renamed; the `/admin/corporate-memory`
  entry in `app/initial_workspace_default/.claude/skills/agnes-web-guide/
  references/admin-pages.md` gains a clause naming the follow-ups field so
  the agent describes the same page the admin sees.
- `changelog.d/next-actions-memory-loop.md` with `### Added` bullets for the
  three slices.
- Docs: `services/corporate_memory/README.md` (data model, source baseline,
  a "Follow-ups" section), `docs/observability.md` (events + endpoint),
  `docs/architecture.md` chat section gets one paragraph pointing here.

## 6. Testing

- **JS structural pins** (this repo has no jsdom): the accept POST is reached
  only from the send path, never from a chip's click handler; the never-
  autosend guard stays green; `edited` is computed from a comparison, and
  `sentText` never appears in the POST body; the memory fetch is wrapped so
  no failure reaches the reader.
- **`app/chat/next_actions.py`** unit tests: `extract_next_actions` mirrors
  the JS extractor's cases (`tests/test_chat_tool_rendering_ui.py`'s table),
  normalisation is idempotent and locale-safe.
- **Accept endpoint:** unknown text → 400; foreign turn → 404; stranger →
  404; restricted principal rejected; event props exact; DuckDB → typed 501.
- **Memory endpoint:** audience/domain visibility, agent-scope narrowing,
  no-block → empty, overlap ranking, query gate, dedupe against model chips,
  `offer` event emitted once, DuckDB → typed 501.
- **Repository** (`tests/db_pg/test_knowledge_follow_ups_pg.py`): replace-all
  semantics, cascade on item delete, `match` predicate against every
  visibility case, ref validation.
- **Mining job:** threshold and override, unedited-only, per-ref grouping,
  candidate cap and ordering, id stability, pending-only update, non-pending
  untouched, no user on the item, DuckDB skip, empty window.
- **Telemetry read + CLI:** windows, derived `offered.model`, rates with zero
  denominators, 501 on DuckDB, CLI table and `--json`.
- **Gates:** posture, catalog, smoke, triple-surface, api-docs, registry
  ratchets, alembic round-trip, changelog integrity, `scripts/verify_syncmap.py`.

## 7. Rollout and measurement

1. Slice 1 lands first and alone is useful: the acceptance rate of today's
   chips is the baseline every later change is judged against.
2. Slice 2 ships with an empty table; the first follow-ups are authored by
   hand on a dev instance to verify the chip, the badge and the gates live.
3. Slice 3 produces its first proposal only when three readers took the same
   suggestion after the same ref within 90 days. On a small instance that may
   take weeks; a manual enqueue with `min_distinct_users: 1` exercises the
   path end to end on a dev VM without changing the production bar.
4. Position bias: the memory chip always sits third, so its acceptance rate
   is not directly comparable to the first model chip's. Report per source
   and per position before drawing conclusions; reordering is a later,
   measured change.

## 8. Deferred

- Landing starters from memory: an agent scoped to a memory domain offering
  that domain's follow-ups (the `memory_domain` placeholder kind). Same data,
  different resolver; its own change.
- Re-proposing after rejection or approval when new candidates appear.
- Near-duplicate grouping of chip texts (token Jaccard, as the collector's
  dedup guard does) instead of exact normalised equality.
- Boosting an approved follow-up's item confidence from its own acceptance
  evidence.
- Slack and the agent API: neither renders chips; if either grows a
  suggestion surface it should reuse §2.3 unchanged.
