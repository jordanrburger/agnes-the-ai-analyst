# M14 Surfaces — outline

**Goal:** Give a person one place for everything Agnes keeps for them: the page **What Agnes remembers** at `/me/memories`, with *About you* (their notes and their setting) and *From your organisation* (the items they receive). `/memory/items` redirects to it. Under it sit the person's own routes (`/api/me/memory/*`) and the CLI (`agnes memory notes …`, `agnes memory settings`). The setting is one choice, Ask or Auto (default Auto), with Off still available, and what Agnes keeps reaches the person through one Inbox path. An agent's notes get their own panel on the agent's page, planned separately.

**Status:** outline (ruling A4, 2026-10-15). Re-plan in full with superpowers:writing-plans once M13 has merged; use the names main has then.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md): §5.4.1 (auto-apply and its safeguards), §5.5 (agent lessons on their own track), §6 (hard erase), §7.3 (admins), §9 (promotion), §11 (surfaces), §14 (M14), §17 decisions U5, U8, U18, and §18 Q8.

**Builds on:** [`2026-10-12-unified-memory-m11-notebooks.md`](2026-10-12-unified-memory-m11-notebooks.md) and [`2026-10-14-unified-memory-m13-moving-between-scopes.md`](2026-10-14-unified-memory-m13-moving-between-scopes.md).

## Scope

- **The hold, in one place.** `AUTO_APPLY_HELD` and `automatic_capture_state()` (`off` or `held` until M9b exists) in M9's `src/corporate_memory/personal_capture.py`. The constant drives `always_pending=True` in M9's router and nothing else, so lifting the hold later is a one-line PR. Kept only while the hold stands (see Open questions).
- **The person's note routes,** in `app/api/me_memory.py`: `GET /api/me/memory/notes` gains `q` and `limit`; new `GET` and `PATCH /api/me/memory/notes/{memory_id}`; `DELETE` gains `?erase=true`. The PATCH actions are `approve` (with optional edited `content`), `edit`, `archive`, `restore`, `promote` and `withdraw`. A `personal_reader` resolves `MemoryReader.notebook_of_user` for every route; one `_note_rows` serializes every row with M13's promotion state and conflict card and M12's in-budget flag.
- **The setting and the promotion draft.** `GET` and `PUT /api/me/memory/settings` carry the one setting (Ask or Auto, default Auto; Off available) plus `personal_available`, `organisation_available`, `automatic_capture` and `budget_chars`. `POST /api/me/memory/notes/{memory_id}/promotion-draft` returns M13's `PromotionDraftOut`. The setting change is audited as `memory.settings_change`.
- **The sync-map surfaces for the new routes:** the audit catalog entry, the write and read posture of each route, `_EXEMPT` reasons in the triple-surface map (no MCP tool), the `docs/api-reference.md` section `/api/me/memory — what Agnes remembers about you` with the paths list, and the regenerated OpenAPI snapshot and web types.
- **The CLI,** in `cli/commands/memory_user.py`: `agnes memory notes list [TERM] [--status] [--limit] [--json]`, `show`, `remove` (unchanged, with a hidden `archive` alias), `delete` (the hard erase, with `--yes`), `suggest "<fact>"` (unchanged), and `agnes memory settings`, which shows the setting and names the page. A `memory_note_not_found_hint` in `cli/query_hints.py`, and two *Server-only reads* rows in `command-ux.md`.
- **One page, one address.** `app/memory_page.py` (`memory_page_available`, `memory_page_visible`): the page opens when either personal memory or corporate memory is on. The SPA guard and access key `memory_page`, the docs gate, the nav entry, the Library link, and `GET /memory/items` as a `308` to `/me/memories?view=organisation`. The old received-items route file and its test go.
- **The page.** `/me/memories` stays one React route on the `IndexPage` archetype in sections mode, with two `ViewTabs`: *About you* (the default) and *From your organisation* (`?view=organisation`). *About you* leads with the notes in use, shows **Waiting for you** only when notes wait for the person (Ask, or capture still held), and keeps **Removed**. The setting control offers Ask and Auto, with Off. Each active note outside the budget says "Not loaded: over the limit". M13's promotion dialog, marks and organisation line are reused, with a withdraw action on a note under review. Row actions move to `web/src/features/user-memory/actions.tsx`. *From your organisation* has **Used for you** (today's search and domain filter) and **Dismissed**.
- **One Inbox path** (ruling U5-3). Personal notices go through `app/services/rolling_notify.py::announce_count` (#4464 S2): "Agnes remembered N things about you" as an Update under Auto, or "Agnes wants to remember N things" as work under Ask, keyed `memory_remembered:<user_id>`, linking to `/me/memories`, called after the router writes and after each decision on the page; a count of 0 closes the item. Agent owners get an Inbox item when lessons wait (ruling A1(b)): "N lessons from <agent> wait on you", through the same seam, linking to that agent's notes panel. The organisation memory-review queue is one rolled-up admin queue (#4464 S1), a small PR of its own after S1 lands.
- **An agent's notes panel on the agent's page** (ruling A3). Agent notes get an owner-facing notes panel on the agent's own page (the `/agents` builder page): pending lessons with approve and dismiss, active notes, share and unshare, and promote. This panel is its own milestone or task, to be planned separately; M14 does not plan or build it.
- **The person page for admins, and the admin CLI.** A **Personal memory** section (counts only: in use, waiting, removed, last saved) and an **Erase personal memory** menu item with a confirm on the React head of `/admin/users/{user_id}`, over M11's routes; a check that `agnes admin user memory summary|erase` takes an id or an email, `--json`, `--yes` and prints what it erased, completed where M11 left it short.
- **Docs and verification.** `app/user_docs/chat-memory.md` (the page, the setting, the CLI), `corporate-memory.md` (links to the new view), `agents.md`, `cli-and-claude-code.md`; both copies of `agnes-web-guide/references/user-pages.md`; the **User Memory** entry in `GLOSSARY.md` through `agnes-domain-language`; one `changelog.d/` fragment; the gated benchmark.

## Rulings to carry

Binding spec text (§11, U8, §5.5), restated:
- `/me/memories` becomes **What Agnes remembers** with *About you* and *From your organisation*; `/memory/items` redirects to it. React, as both pages already are.
- The CLI never uses `--scope` for a Memory Scope (it is reserved for `auto|local|server`). Every new route declares its audit posture, catalogues its actions through `log_safe`, and gets a CLI command and an MCP classification, per the sync-map.
- `remember` keeps its signature, `knowledge_search` hits carry their origin label, and no MCP tool lists, approves, edits or deletes memory: an agent never curates its own memory.
- `app/user_docs/` pages on memory are updated in each milestone that changes what a person sees.

Decisions of 2026-10-15 (Jordan Burger):
- **One setting, Ask or Auto, default Auto** (ruling U5-1). Under Auto, what the person tells Agnes is kept at once and the chat shows "Remembered: X" with **Undo** and **Edit**; Vašek Nosek's #4517 builds that in-chat part. Under Ask, a note waits until the person saves it. Off stays available. This replaces the three-value off/propose/auto choice and the "Waiting for you"-centric copy, and supersedes §18 Q8's default of `propose`. If the default flips for existing users who never chose, each of them is told once.
- **Agent notes live on the agent's page** (ruling A3): "a notes panel on the agent's page; 'Your agents' drops out of M14". No *Your agents* view, no owned-agents or lessons queries on the person's page, no façade `shared` filter for it, and no `agent_lessons_available` on the person's settings route: that field only fed *Your agents*; whether the panel needs its own availability flag (corporate memory, agent profiles and `agent_memory_capture` on) is the panel plan's call, on the agents API rather than `/api/me/memory/settings`.
- **One Inbox path** (ruling U5-3) and **an Inbox item for agent owners** (ruling A1(b)), as in Scope. Build on #4464's seams, never a second mechanism; if #4464's names differ when it lands, use main's.

Decisions of 2026-10-14 and the review blocks:
- **The person's REST path is `/api/me/memory/notes`, not `/items`.** Plain `DELETE` archives, as it ships; `?erase=true` is §6's hard erase, refused for a note in use; `agnes memory notes remove` archives; `agnes memory notes suggest "<fact>"` keeps today's meaning, a new fact for everyone.
- **Raising consent needs the person at the page, never a token** (Vašek Nosek's point 4). Claude Code on the laptop holds the person's PAT, so a token that can raise consent lets an agent approve or rewrite its own notes. `PUT /api/me/memory/settings`, the promotion draft, and the PATCH actions `approve`, `edit`, `restore` and `promote` answer `403 session_required` ("Open What Agnes remembers to do this") to any non-interactive credential (`non_interactive_credential_kind`). `GET`, `archive`, `withdraw` and `DELETE` (with or without `erase`) keep taking the token: they only lower what Agnes keeps or shares. The CLI therefore drops `approve`, `edit`, `restore`, `promote` and `settings set`, and the earlier `suggest --from <id>` (a promote) goes with them; the API and CLI references say which actions need the page.
- **A credential that is not the person** (a chat sandbox, a connector token, an agent token) is refused on every route with `403 sandbox_credential_not_allowed`, as `current_user` does today.
- **A person can withdraw a promotion** (Vašek Nosek's point 11): the PATCH action `withdraw` calls M13's withdrawal, so a note no longer reads "Under review" for ever.
- **The hold.** Automatic capture always writes pending until M9b ships the gates (U5 ruled 2026-10-15); lifting U5 does not by itself let agent lessons auto-apply, and M9a's agent router is not touched. The cross-plan review keeps only the hold in M14: there is no `auto_apply_allowed`, and the gates of §5.4.1 (first-person and instruction checks, the next-chat notice, the "added automatically" mark) are milestone M9b's.
- **The budget comes from M12** (cross-plan review, Vašek Nosek's point 15). `_note_rows` computes `in_budget` with M12's `within_share(..., PERSONAL)`, and `budget_chars` is `quota(PERSONAL) × CHARS_PER_TOKEN`, the same number delivery uses; nothing imports `_MEMORY_BUDGET_CHARS` or `_in_budget_ids`.
- **Each note outside the budget says so** (Vašek Nosek's gap list, #4475): every active row whose `in_budget` is false carries "Not loaded: over the limit". A save is never refused for the budget: the budget is an admin setting that can shrink, and refusing would keep the oldest notes over the newest.
- **The setting's copy names only typed chats** (§18 Q5, reversed 2026-10-14).
- **U18 needs no redaction in the façade:** M9a's router writes the agent's owner as `written_by_user_id`, no session id, and only the conversation's date in `reason`. The agent notes panel keeps that: no row names the caller who taught a lesson.
- **The merged page opens when either half is on:** personal memory or corporate memory.
- **The isolation sweep covers the new routes:** `/api/me/memory` joins its `PREFIXES`, and the owner's own reads of `/api/me/memory/notes*` go on M11's `OWNER_READS`.

M14's own rulings:
1. **The hold is one constant, read by the router and by the settings route,** not an admin setting: it is a product decision pending one review. An instance that needs to lift it on its own waits for a release.
2. **The person's promotion follows M13's façade shape:** the PATCH action `promote` with the statement as `content`, plus the draft route. It calls `promote_note(agent=personal_notebook(user), …)` and `draft_statement`; the default agent is created on first use, as `POST /api/me/memory/notes` does, and carries no `agent_id` on the signal. No parallel promotion service.
3. **The person's promotion audit row carries no link or signal id:** `agent.memory.promote` writes `{memory_id, surface, statement_length}`, because the signal's thread is `promotion:<link id>` and either id in a row an admin can read would join the organisation's signal to the person's note. M13's façade row writes neither id either.
4. **Page layout:** `IndexPage` in sections mode, `ViewTabs` in `views`, the view in `?view=`. The sections stay in the route file, so its `web/ux-exemptions.json` entry still covers them. (`UrlTabs` instead would be a change inside the one route file.)
5. **`/memory/items` forwards nothing but the search:** a `308` to `/me/memories?view=organisation`, keeping only `q` and `domain`; `view=dismissed` maps to the organisation view, where Dismissed is a section.
6. **The admin's person page gets the counts and the erase on its React head** (§11, *Web, admin*), counts only and never a note's text (§7.3). The Jinja twin at `/_legacy/admin/users/{user_id}` got them in M11; if it did not, add them there too and say which head carries what.
7. **With the setting Off, only `approve` is refused** (`403 memory_writes_disabled`). Edit, remove, restore, delete and promote still work, so a person can always clean up their notes.

Other carried rules:
- **Erasing a waiting note records a decline** (`record_personal_decline`), so capture does not propose it again; M11's `erase` deletes the note's link rows and nothing else (§9). Archive of a removed note is a silent no-op, and approve without text on a note that is not waiting is a 200 no-op, as today.
- **Audit actions stay under the catalogued `agent.memory.` prefix,** with `surface` telling the person's routes apart.
- **Postgres only, no migration, no new store.** On the DuckDB app-state backend, note and settings writes answer `404 memory_unavailable`, `GET /api/me/memory/settings` answers 200 with both halves unavailable, and the page redirects home.
- **Compatibility:** every existing `/api/me/memory/notes` call keeps its meaning; `agnes memory notes add|suggest|remove|list` keep their arguments; `config/claude_md_template.txt` and the chat line's hint (`agnes memory notes remove <id>`) stay true unchanged.
- **Ownership:** `/me/memories`, `/api/me/memory/notes` and `agnes memory notes` are Zdenek Srotyr's; ask him for review and do not arm auto-merge until he approves.
- **The company-brain benchmark** ("personal stays personal" and the isolation gates) is gated on Jordan Burger approving the spend and a working bench key; bench runs are paused for budget until 2026-11-01. Without both, record the deferral and keep the PR in draft.

## Depends on

Verify each on main at re-plan time; where a name differs, use main's.
- **M11:** `MemoryReader.notebook_of_user`; `memory_notes_repo()` with `get`, `list`, `approve`, `archive`, `restore`, `update_content` and `erase`, each with `reader=`; `user_memory_settings_repo().get_mode` and `set_mode`; `personal_mode`; the façade routes and `_serialize_memory`; `GET /api/admin/users/{user_id}/memory/summary`, `DELETE /api/admin/users/{user_id}/memory` and `agnes admin user memory summary|erase`; `OWNER_READS`.
- **M12:** `within_share`, `quota`, `PERSONAL`, `CHARS_PER_TOKEN`, `get_memory_rules_budget`.
- **M13:** `promote_note`, `draft_statement`, `promotion_available` and the withdrawal; `PromotionOut`, `OrganizationStatementOut`, `PromotionDraftOut`, `MemoryRow.promotion`, `MemoryRow.organization_statement`, `MemoryListResponse.can_suggest`, `_promotion_out`, `_PROMOTION_REFUSALS`; `memory_item_links_repo().latest_for_items`; `organization_statements_for`; `PromoteNoteDialog` and the marks in `columns.tsx`; the audit actions `agent.memory.promote`, `agent.memory.promotion_draft`, `agent.memory.promotion_withdraw`.
- **M9:** `personal_capture_on`, `route_personal`, `_route_batch`'s `always_pending`, `record_personal_decline`, `content_hash`.
- **Outside the memory plans:** #4464 S2 (`rolling_notify.announce_count`) and S1 (the rolled-up admin queue); #4517 (the in-chat "Remembered" notice with Undo and Edit); on main, `non_interactive_credential_kind`, `chat_user_memory_available`, `user_memory_page_visible`, `delivery_enabled`, and the `IndexPage`, `IndexSection`, `ViewTabs`, `RowActions`, `ConfirmAction`, `Note`, `StateView` patterns.

## Tests the re-plan owes

- While the hold stands, a captured note that would pass every gate still lands pending under Auto, and the settings route says `held` (exception 2); M9's routing test pins the hold off for the block that checks the gates. Only if the hold survives the open question below.
- A person curates their own notes (approve with edited text, find by search, erase refused while in use, archive then erase) and reaches nobody else's: another person's note id answers `404 memory_not_found` on get, patch and erase; with the setting Off only `approve` is refused; a chat sandbox token is refused (basic coverage, and exception 2 for the other person's note and the credential).
- The person's PAT gets `403 session_required` on `approve` and on `PUT /settings`, and `200` on `archive` (exception 2).
- The settings route reports the setting and the capture state, accepts Ask, Auto and Off and refuses an unknown value (`422`), refuses a connector token; a note in use is drafted and promoted once, a second promote answers `409 promotion_pending`, and the promotion's audit row holds only `memory_id`, `surface` and `statement_length` (basic coverage, and exception 2 for the audit row and the credential).
- The CLI lists, shows, removes and erases a note through the server, its list ends with `source: server`, and a missing note points to `agnes memory notes list` (basic coverage; the command-UX contract, not copy).
- The page opens with either half on, and `/memory/items` forwards only `q` and `domain` (basic coverage, and exception 2 for the address built from the caller's query).
- The web route test is re-pointed to the person routes; the setting control sends the value the person picks, each way (basic coverage); the received-items dismissal test moves in from the deleted file; the tests that pinned copy, or the no-default-agent empty state that no longer exists, are deleted.
- Kept passing unchanged: M13's `tests/db_pg/test_memory_promotion_route_pg.py` (the façade is untouched) and the existing `/api/me/memory/notes` tests.
- No new test for the admin page or the docs: the page only wires M11's tested routes and is verified by running it.

## Review Focus

1. **Someone else's note id** on any `/api/me/memory/notes/{id}*` route answers `404 memory_not_found`, exactly as an id that does not exist.
2. **A credential that is not the person** (sandbox, connector, agent token) is refused on every write, the erase, the draft and the settings; **the person's own PAT** cannot raise consent (`403 session_required` on approve, edit, restore, promote, the draft and `PUT /settings`).
3. **Auto while the hold stands:** a captured note that passes every gate still lands pending, and the settings route says `held`.
4. **An erase aimed at a note in use** (an old CLI's `remove`, or `erase=true` on an active note) never hard-erases it.
5. **The audit row of a person's promotion** carries neither the signal id nor the link id.

## Open questions

- ~~Does Auto also cover captured notes?~~ Answered by the ruling (spec §5.4.1, U5): yes, the one setting covers both `remember` and automatic capture. Captured notes keep waiting only until M9b ships the gates; then Auto applies them, so `AUTO_APPLY_HELD` and `automatic_capture` survive until M9b and go with it.
- ~~How someone who never chose is told, and whether storage can tell~~ Answered in M11's amendment: no `user_memory_settings` row means "never chose" and reads as Auto; the migration writes rows only for explicit choices; such a person sees one notice before their first chat under Auto ("Agnes now saves what you tell it to remember. Change this on What Agnes remembers."). The page shows the same line once.
- ~~Stored values~~ Answered in M11's amendment: `ask`, `auto`, `off`.
- The agent notes panel on the agent's page: its own milestone or a task of a later one, whether the `/agents` builder needs its React notes panel first, and what availability flag it reads.
- Whether the CLI gains a `withdraw` command, since the route takes a token.
- #4464's final names for S1 and S2, and #4517's notice shape, once they land.

The eventual PR body carries `Refs #3258`, `Refs #3113` and `Refs TEAG-293`.
