# M14 Surfaces Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give a person one place for everything Agnes keeps for them: the page **What Agnes remembers** at `/me/memories`, with *About you* (their notes and the setting) and *From your organisation* (the items they receive). `/memory/items` redirects to it. Under it sit the person's own routes (`/api/me/memory/*`) and the CLI (`agnes memory notes …`, `agnes memory settings`). The page stays truthful while Zdenek Srotyr's U5 re-review holds automatic capture to always-pending.

**Architecture:**
- **One set of person routes.**
  - `app/api/me_memory.py` already serves `/api/me/memory/notes` (list, add, remove) for the laptop CLI. It grows the rest of spec §11's REST row: get, approve, edit-then-approve, edit, archive, restore, erase, the promotion and its draft, and the settings.
  - Every route reads through M11's `MemoryReader.notebook_of_user`, so a route cannot reach a note that is not the caller's.
  - The promotion routes call M13's own service: `promote_note`, `draft_statement`, `promotion_available`. They define no parallel one.
- **One page.**
  - `/me/memories` stays one React file route on the `IndexPage` archetype in sections mode.
  - `ViewTabs` pick the view:
    - *About you* (the default);
    - *From your organisation* (`?view=organisation`);
    - *Your agents* (`?view=agents`), shown only to the owner of an agent with notes waiting (spec decision of 2026-10-14).
  - The received-items route file is deleted. `/memory/items` becomes a 308 handled in `app/web/router.py`.
- **One source for the hold.** A code constant in M9's capture module decides whether automatic capture may apply a note. The router and the settings route both read it, so the page cannot describe a behaviour the router does not have.
- **No new store, no migration.** Everything sits on M11's tables and M13's promotion service.

**Tech Stack:** Python 3.13, FastAPI, pydantic, Typer, React and TypeScript (TanStack Router and Query, `@keboola/design`, the `web/src/patterns` catalogue), vitest, pytest with the `pg` marker.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md): §5.4.1 (auto-apply and its safeguards), §5.5 (agent lessons on their own track), §6 (hard erase), §7.3 (admins), §9 (promotion), §11 (surfaces), §14 (M14), §17 decisions U5, U8, U18, and §18 Q8.

**Builds on:** [`2026-10-12-unified-memory-m11-notebooks.md`](2026-10-12-unified-memory-m11-notebooks.md) and [`2026-10-14-unified-memory-m13-moving-between-scopes.md`](2026-10-14-unified-memory-m13-moving-between-scopes.md).

## Global Constraints

- **Cross-plan review of 2026-10-14** (supersedes anything below that contradicts it):
  - **Task 1 carries only the hold.** `AUTO_APPLY_HELD` drives `always_pending=True` in M9's router and nothing else: there is no `auto_apply_allowed`, M9's `_store` takes no `quote`, and M9's routing test asserts every captured note is `pending` under `auto`. The gates of spec §5.4.1 (first-person and instruction checks, the next-chat notice, the "added automatically" mark) are milestone M9b, planned after the U5 re-review; M14 neither builds nor tests them. `automatic_capture_state()` returns `off` or `held` until M9b exists.
  - **The budget comes from M12.** M14 builds after M12: it imports neither `_MEMORY_BUDGET_CHARS` (M12 deletes it) nor `_in_budget_ids(reader)` (M12 changes its signature). The page's "in use" count and character figure read M12's `within_share` for the personal share (`quota(PERSONAL) × CHARS_PER_TOKEN`), the same number delivery uses.
  - **"Your agents" lists only the agent's own lessons.** The view reads the owner's agents' notes at `agent:<id>` with `status=pending` (M9a's router writes them shared), never a caller's `agent:<id>/user:<caller>` notes, and its rows carry no `written_by_user_id` or `source_session_id` (U18, spec §11).
  - **Devin review of 2026-10-14:**
    - **"Your agents" never fetches a caller's note.** The façade's list route gains `shared: bool | None = None`; with `shared=true` the owner's read uses `MemoryReader.agent_shared(agent_id)` (M11), which admits `agent:<id>` and no `agent:<id>/user:*` note, so a caller's private notes never leave the server. `agentLessons` passes `shared: true`. Task 2's route test adds one case: an owner's `shared=true` list of an agent with one caller-private and one shared pending note returns only the shared one (exception 2).
    - **The view loads with agent capture, not personal memory.** `GET /api/me/memory/settings` returns `agent_lessons_available` (corporate memory, agent profiles and `agent_memory_capture` on), and the owned-agents and lessons queries are enabled by it, so an owner on an instance with personal memory off still sees and decides their agents' lessons.
    - **The setting's copy names only typed chats** (spec §18 Q5, reversed 2026-10-14).
  - **Vašek Nosek's review of 2026-10-14** (#4481; supersedes the tasks below where they differ):
    - **Turning consent up needs the person at the page, never a token** (his point 4). Claude Code on the person's laptop holds their personal access token and runs `agnes memory notes`, so a token that can raise consent lets an agent approve or rewrite its own notes. `PUT /api/me/memory/settings`, `POST /api/me/memory/notes/{memory_id}/promotion-draft`, and the PATCH actions `approve`, `edit`, `restore` and `promote` answer `403 session_required` to any non-interactive credential, with the message "Open What Agnes remembers to do this". The rest (`GET`, `archive`, `DELETE` with or without `erase`) keep taking the token: they only lower what Agnes keeps. In `app/api/me_memory.py`:

      ```python
      _SESSION_ONLY_ACTIONS = frozenset({"approve", "edit", "restore", "promote"})


      def _require_interactive(request: Request) -> None:
          if non_interactive_credential_kind(request) is not None:
              raise HTTPException(
                  status_code=403,
                  detail={"code": "session_required", "message": "Open What Agnes remembers to do this"},
              )
      ```

      importing `non_interactive_credential_kind` from `app.auth.dependencies`. `put_settings` and `draft_note_promotion` call it first; `act_on_note` calls it when `body.action in _SESSION_ONLY_ACTIONS`. Each of the three routes takes `request: Request`. Task 2's test adds one case (exception 2): the person's PAT gets `403 session_required` on `approve` and `PUT /settings`, and `200` on `archive`. Task 5's CLI drops `approve`, `edit`, `restore`, `promote` and `settings set`; it keeps `list`, `show`, `remove` and `erase`, and `agnes memory settings` shows the setting and names the page. The API reference (Task 4) and the CLI reference say which actions need the page. This replaces the "every route takes the person's session or a personal access token" sentence everywhere it appears.
    - **Build after Jordan Burger's U5 ruling** (his point 9). The setting's three values (`off`/`propose`/`auto`), the "Waiting for you" view and the notice wording all follow U5-1. If it rules one Ask/Auto setting defaulting to Auto with "Remembered: X [Undo] [Edit]", re-plan Tasks 3, 5, 7 and 9 on that model before building any of them.
    - **The budget comes from M12's `within_share`, not `_in_budget_ids`** (his point 15). `_note_rows` computes `in_budget = {note["id"] for note in within_share(memory_notes_repo().list_active(reader=reader), PERSONAL)}`, importing `within_share` from `app.chat.session_memory` and `PERSONAL` from `src.corporate_memory.allocation`; the import of `_in_budget_ids` from `app.api.agents_admin` goes, and the Consumes entry "`_in_budget_ids`, listing with a reader (M11 Task 5)" becomes M12's `within_share`.
    - **A person can withdraw a promotion** (his point 11). `NoteActionRequest.action` gains `withdraw`, which calls M13's withdrawal (its review block), so a note no longer reads "Under review" for ever. `withdraw` lowers what is shared, so a token may send it.
    - **"Your agents" is half a surface** (his point 10). Pending lessons with Save and Dismiss only, while active notes, callers' notes, sharing and promotion stay CLI-only. Whether agent memory belongs on the agent's own page (the builder has no notes panel) instead of the person's page is for Jordan Burger; until then Task 7 builds nothing more of it.
  - **Each note outside the budget says so** (Vašek Nosek's gap list, #4475; Task 7 builds it, in `noteColumns`). Today `/me/memories` shows one warning ("Some notes are over the limit and are not loaded") but not which notes. Every active row whose `in_budget` is `false` (M12's `within_share` for its scope) carries the status cell "Not loaded: over the limit", on About you and under Your agents, through `noteColumns`. A save is never refused for the budget: the budget is an admin setting that can shrink, and refusing would keep the oldest notes over the newest.
  - **Inbox notices, if U5-3 is ruled** (Vašek Nosek's U5 review on #4314; recommendation: one notification path). Build on #4464's seams, never a second mechanism:
    - **Personal:** "Agnes remembered N things about you" is `app/services/rolling_notify.py::announce_count(user_id, payload, count, *, resolution)` (#4464 S2). `payload` is the normal inbox envelope with `event_key = "memory_remembered:<user_id>"`, `target_type`/`target_id` on the person, and the URL `/me/memories`. `count == 0` closes the item as handled, and a higher count re-arms it. It is an Update, not added to `NEEDS_YOU_KINDS`, unless notes are waiting for the person (Ask), in which case it is "Agnes wants to remember N things" and is work. Call it after the router writes and after each decision on the page.
    - **Organisation:** "Memory review: N items wait on you" is one rolled-up admin queue (#4464 S1): a `_Queue` row in `src/repositories/admin_queue_items_pg.py`, a `SignalSpec` in `app/web/admin_signals.py` (zone `needs_you`, severity `action`), a card builder in `_CARDS`, the `_QUEUE_NOUNS` pair and the `_OUTCOMES` texts in `app/services/admin_queue_notify.py`, with the key in `ROLLED_UP_QUEUES`, and `@refreshes_admin_queue` on the review decide paths. A small PR of its own after #4464 S1 lands, not part of this milestone.
    - Nothing here is built before U5-3 is ruled. If #4464's names differ when it lands, use `main`'s.
  - **The isolation sweep covers the new routes.** Add `/api/me/memory` to the sweep's `PREFIXES`; the owner's own reads of `/api/me/memory/notes*` go on M11's `OWNER_READS` allow-list.

**From the spec, verbatim:**

- §11: "The CLI must not use `--scope` for Memory Scope: CLAUDE.md reserves it for `auto|local|server`. Every new route declares its audit posture, catalogues its actions in `src/audit_events.py` through `log_safe`, and gets a CLI command and an MCP classification, per the `CONTRIBUTING.md` sync-map."
- §11, *Web, person*: "`/me/memories` becomes **What Agnes remembers** with two sections: *About you* (Waiting for you, Active, Removed; the setting) and *From your organisation* (received items, dismiss, report). `/memory/items` redirects to it (M14). React, as both pages already are."
- §11, *MCP*: "`remember` keeps its signature. `knowledge_search` hits carry their origin label. No MCP tool lists, approves, edits or deletes memory, as ruled for M6 (plan ruling 8): an agent never curates its own memory."
- §11, *User docs*: "`app/user_docs/` pages on memory are updated in each milestone that changes what a person sees."
- U8: "One: **What Agnes remembers** at `/me/memories`, with *About you* and *From your organisation*; `/memory/items` redirects."
- §18 Q8: "Re-opened by U5's counter-proposal: automatic capture applies on write only under `auto`, which the page does not offer today. Default: the page offers "Save what I tell Agnes automatically" beside on and off, defaulting to on (`propose`) until the safeguards have run on the dev instance."
- §5.5, point 4: "One click approves or dismisses, on the agent's notes (`/api/v1/agents/{id}/memories`, `agnes agent memory …`). Under U5's hold it always waits, whatever the agent's `memory_write_mode`; `off` refuses, as for the agent's own writes."

**Spec decisions of 2026-10-14** (Jordan Burger, written into the spec alongside this plan; they replace the matching rows of §11):

- **The person's REST path is `/api/me/memory/notes`, not `/items`.** The compatibility rules:
  - plain `DELETE /api/me/memory/notes/{id}` takes a note out of use (archive), as it ships;
  - `?erase=true` is the hard erase of spec §6, refused for a note in use;
  - `agnes memory notes remove` archives;
  - `agnes memory notes suggest "<fact>"` keeps today's meaning, a new fact for everyone;
  - `agnes memory notes suggest --from <id>` promotes one of the person's notes in use.
- **The U5 hold.** Automatic capture always writes pending until Zdenek Srotyr's U5 re-review. Lifting U5 does not by itself let agent lessons auto-apply.
- **Agent lessons on the merged page.** *What Agnes remembers* lists an agent owner's waiting agent notes in a view of its own, *Your agents*, shown only to an owner who has some. It reads and acts through the façade.
- **U18 needs no redaction in the façade.** M9a's router writes the agent's owner as `written_by_user_id`, no session id, and only the conversation's date in `reason`.
- **The merged page opens when either half is on:** personal memory or corporate memory.

**For this milestone:**

- **Order.** Build after M11, M12 and M13 are merged, so after M9, M9a and M10 too, and after Jordan Burger's U5 ruling (see the review block above). M14 uses M12's budget (cross-plan review below). This milestone moves surfaces Zdenek Srotyr owns (`/me/memories`, `/api/me/memory/notes`, `agnes memory notes`). Ask him for review, and do not arm auto-merge until he approves.
- **The hold stands.** This PR does not lift it. It makes the hold one constant (Task 1) that the page reads, so lifting it later is a one-line PR that changes the page's wording without touching the page.
- **Names from M11's Produces blocks, used exactly:**
  - `MemoryReader.notebook_of_user(user_id)` (`src/corporate_memory/scope.py`);
  - `memory_notes_repo()` with `get`, `list`, `approve`, `archive`, `restore`, `update_content` and `erase`, each taking `reader=`;
  - `user_memory_settings_repo().get_mode` / `set_mode` (`src/repositories/user_memory_settings_pg.py`);
  - `personal_mode(user_id)` (`app/chat/user_memory.py`);
  - `_in_budget_ids`, listing with a reader (M11 Task 5);
  - the façade routes `/api/v1/agents/{agent_id}/memories*` and `_serialize_memory`;
  - the admin routes `GET /api/admin/users/{user_id}/memory/summary` and `DELETE /api/admin/users/{user_id}/memory`, and `agnes admin user memory summary|erase` (M11 Task 7).
- **Names from M13's Produces blocks, used exactly:**
  - `src/corporate_memory/promotion.py`:
    - `promotion_available() -> bool`;
    - `promote_note(*, agent: dict, note_id: str, user_id: str, statement: str, cfg) -> dict`, which returns the link row with `signal_id`, and refuses with `SuggestRefused(status_code, code)`: `501 organization_scope_unavailable`, `400 empty_statement`, `413 statement_too_long`, `429 memory_rate_limited`, `404 memory_not_found`, `409 memory_not_active` or `409 promotion_pending`;
    - `Draft(statement, drafted, pii_findings, directive_findings)`, and `draft_statement(note_text: str, *, user_id: str, extractor=None) -> Draft`, which never raises.
  - In `app/api/agents_admin.py` (M13 Task 6):
    - `PromotionOut` (the link state: `id, status, target_kind, target_action, target_ref, created_at, decided_at`), `OrganizationStatementOut` and `PromotionDraftOut` (`statement, drafted, pii_findings, directive_findings`);
    - `MemoryRow.promotion` and `MemoryRow.organization_statement`, and `MemoryListResponse.can_suggest`;
    - `_serialize_memory(row, in_budget_ids, *, promotion=None, organization_statement=None)` and `_promotion_out(link)`;
    - `_PROMOTION_REFUSALS`;
    - the façade's PATCH action `promote` (on an **active** note; `suggest` stays M5a's, on a **pending** one) and `POST /api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft`.
  - `memory_item_links_repo().latest_for_items(item_ids, *, reader)` (M13 Task 3) and `organization_statements_for(rows, user)` in `src/corporate_memory/note_context.py` (M13 Task 7).
  - `web/src/features/user-memory/PromoteNoteDialog.tsx`, with props `note, draft, drafting, busy, onCancel, onSubmit`, and the marks and organisation line in `columns.tsx` (M13 Task 8).
  - The audit actions `agent.memory.promote` and `agent.memory.promotion_draft` (M13 Task 6).
- **MCP.** No new tool. Every new path is `_EXEMPT` in the triple-surface ratchet, with a reason.
- **Postgres only.** No Alembic revision and no `src/db.py` step. On the DuckDB app-state backend:
  - the note and settings writes answer `404 memory_unavailable`, as `/api/me/memory/notes` does today (personal memory needs Postgres);
  - `GET /api/me/memory/settings` answers 200 with both halves unavailable;
  - the page redirects home through its guard.
- **No comments in code.** Tests only under the named exceptions; each test step names its exception, and the PR body lists them. Copy is never asserted. The web tests find controls by role and name in order to click them, and assert only on the requests sent and on which section a record lands in.
- **Compatibility.**
  - Every existing `/api/me/memory/notes` call keeps its meaning.
  - `agnes memory notes add|suggest|remove|list` keep their arguments.
  - The `config/claude_md_template.txt` instructions and the chat line's hint (`agnes memory notes remove <id>`) stay true unchanged.
- **CHANGELOG:** one `changelog.d/` fragment. **User guide:** `app/user_docs/chat-memory.md`, `corporate-memory.md`, `agents.md` and `cli-and-claude-code.md`, in the same PR. **Web guide skill:** both copies of `agnes-web-guide/references/user-pages.md`.
- **No customer-specific names** in anything shipped.
- **Linear:** the PR carries `Refs #3258`, `Refs #3113` and `Refs TEAG-293`.

## Rulings

Each is a call the spec leaves open. The cost line says what it costs if it is wrong.

1. **The hold is one constant, read by the router and by the page.**
   - `AUTO_APPLY_HELD = True` sits in M9's `src/corporate_memory/personal_capture.py`.
   - `automatic_capture_state()` returns `off` (no capture on this instance), `held` (capture on, everything it finds waits) or `gated` (capture on; under `auto`, a note that passes §5.4.1's gates lands active).
   - The page always offers the three choices (Q8) and words the `auto` choice from that state.
   - A code constant, not a setting: the hold is a product decision pending one review, not an admin's choice.
   - M9a's agent router is not touched, and does not read the constant (the spec decision above).

   *Cost if wrong:* an instance that needs to lift the hold on its own waits for a release.
2. **The person's promotion follows M13's façade shape.**
   - It is the PATCH action `promote` on `/api/me/memory/notes/{id}`, with the statement as `content`, plus `POST /api/me/memory/notes/{id}/promotion-draft`.
   - It calls `promote_note(agent=personal_notebook(user), …)` and `draft_statement(note["content"], user_id=…)`.
   - The person's default agent is resolved the way `POST /api/me/memory/notes` already does, created on first use. `promote_note` needs it for its reader and sets no `agent_id` for a default agent.

   *Cost if wrong:* a separate sub-resource later is one route.
3. **The person's promotion audit row carries no link or signal id.**
   - `agent.memory.promote` from `/api/me/memory/notes` writes `{memory_id, surface, statement_length}`.
   - The signal's thread is `promotion:<link id>` (§9), so either id in an audit row an admin can read would join the organisation's signal to the person's note.
   - M13's façade row writes neither id either (settled 2026-10-14).

   *Cost if wrong:* the two rows differ in parameters until they are aligned.
4. **Page layout.**
   - `IndexPage` in sections mode, with `ViewTabs` in `views` and the view in `?view=`.
   - *About you* keeps today's three `IndexSection`s.
   - *From your organisation* has two: **Used for you**, with today's search and domain filter, and **Dismissed**.
   - The sections stay in the route file, so its `web/ux-exemptions.json` entry (`routes/me/memories.tsx`, sections without search) still covers them. Row-action builders move to `web/src/features/user-memory/actions.tsx`.

   *Cost if wrong:* `UrlTabs` (D26) instead of `ViewTabs` is a change inside the one route file; the `view` parameter stays.
5. **`/memory/items` forwards nothing but the search.** It answers `308` to `/me/memories?view=organisation`, keeping only `q` and `domain`. `view=dismissed` maps to the organisation view, where Dismissed is a section.
6. **The admin's person page gets the counts and the erase on its React head** (§11, *Web, admin*).
   - `/admin/users/{user_id}` flipped to React on 2026-10-14, after M11's plan put the counts and the button in the Jinja template (now the `/_legacy` twin).
   - This PR adds a **Personal memory** section with the counts, and an **Erase personal memory** item in the ⋯ menu.
   - The CLI half, `agnes admin user memory summary|erase`, is M11's. Task 8 checks it accepts an email and `--json`, and fills what is missing.
7. **With "Remember things about me" off, only `approve` is refused** (`403 memory_writes_disabled`, M11's rule for **Save for me**). Edit, remove, restore, delete and promote still work, so a person can always clean up their notes.

## Review Focus

Five kinds of input that the existing tests do not cover. Each is pinned by a test in the task that owns it.

1. **Someone else's note id.** Another person's note, or an agent note, sent to any `/api/me/memory/notes/{id}*` route must answer `404 memory_not_found`, exactly as an id that does not exist. Pinned in Task 2's test.
2. **A credential that is not the person.** A chat sandbox token, a connector token or an agent PAT on the new `PATCH`, the erase, the draft or `PUT /settings` must be refused with `403 sandbox_credential_not_allowed`. An agent never curates its own memory or turns its consent up. Pinned in Tasks 2 and 3.
3. **`auto` while the hold stands.** A captured note that passes every gate of §5.4.1 must still land pending, and the settings route must say `held`. Pinned in Task 1's test.
4. **An erase aimed at a note in use.** An old CLI's `remove`, or `erase=true` on an active note, must never hard-erase it. Pinned in Task 2's test.
5. **The audit row of a person's promotion.** It must not carry the signal id or the link id (Ruling 3). Pinned in Task 3's test.

---

### Task 1: The hold, in one place

**Files:**
- Modify: `src/corporate_memory/personal_capture.py` (M9's module: `AUTO_APPLY_HELD`, `automatic_capture_state()`, and the `always_pending` argument in `_route_batch`)
- Test: `tests/db_pg/test_personal_capture_pg.py` (one new test; M9's routing test pins the hold off where it checks the gates)

**Interfaces:**
- Consumes:
  - M9's `personal_capture_on() -> bool`, `auto_apply_allowed(statement: str, quote: str) -> bool` and `route_personal(owner_user_id: str) -> dict[str, int]`, and the test helpers `world` and `_store`;
  - `src.corporate_memory.promotion.promotion_available() -> bool` (M13).
- Produces:
  - `AUTO_APPLY_HELD: Final = True`
  - `CaptureState = Literal["off", "held", "gated"]`
  - `automatic_capture_state() -> CaptureState`

- [ ] **Step 1: Write the failing test** (exception 2: a security property; while the hold stands, no captured note lands active under any setting)

Append to `tests/db_pg/test_personal_capture_pg.py`, reusing M9's `world` fixture and `_store` helper as M11 left them:

```python
def test_while_the_hold_stands_a_captured_note_waits_under_auto_and_the_state_says_held(world, monkeypatch):
    from src.corporate_memory import personal_capture, promotion
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo, user_memory_settings_repo

    monkeypatch.setattr(personal_capture, "personal_capture_on", lambda: True)
    monkeypatch.setattr(promotion, "promotion_available", lambda: True)
    user_memory_settings_repo().set_mode("u1", "auto")
    _store("t-held", "The user's role is data engineer.", quote="I am a data engineer")

    assert personal_capture.route_personal("u1")["written"] == 1
    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_user("u1"))
    assert [(note["status"], note["auto_applied_at"]) for note in notes] == [("pending", None)]
    assert personal_capture.automatic_capture_state() == "held"

    monkeypatch.setattr(personal_capture, "AUTO_APPLY_HELD", False)
    assert personal_capture.automatic_capture_state() == "gated"
    monkeypatch.setattr(personal_capture, "personal_capture_on", lambda: False)
    assert personal_capture.automatic_capture_state() == "off"
```

The statement and the quote are the ones M9's routing test shows passing every gate ("The user's role is data engineer." with "I am a data engineer"), so only the hold can be what keeps the note pending.

- [ ] **Step 2: Run it to verify it fails**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/db_pg/test_personal_capture_pg.py -q -m pg -k hold_stands`
Expected: FAIL. Either the note is `active` (M9 merged with the gates live), or `AttributeError: module 'src.corporate_memory.personal_capture' has no attribute 'automatic_capture_state'` (M9 merged with its fallback, `always_pending=True` as a literal).

- [ ] **Step 3: Implement**

At the top of `personal_capture.py`, beside `PERSONAL_LOOKBACK_DAYS`:

```python
AUTO_APPLY_HELD: Final = True

CaptureState = Literal["off", "held", "gated"]


def automatic_capture_state() -> CaptureState:
    from src.corporate_memory.promotion import promotion_available

    if not (personal_capture_on() and promotion_available()):
        return "off"
    return "held" if AUTO_APPLY_HELD else "gated"
```

`promotion_available()` is M13's name for "corporate memory and session analysis on Postgres", which is the instance condition personal capture also needs (spec §5.4, M9 ruling 1).

In `_route_batch`, the `write_memory` call's argument becomes:

```python
                always_pending=AUTO_APPLY_HELD or not auto_apply_allowed(statement, str(row.get("evidence_quote") or "")),
```

If M9 merged with its fallback (`always_pending=True` as a literal), replace that literal with the line above. `auto_apply_allowed` exists either way: M9's fallback keeps it. Import `Final` and `Literal` from `typing` if the module does not already.

Leave M9a's agent router alone. It writes agent lessons pending by its own rule, and lifting U5 does not change that (the spec decision above).

- [ ] **Step 4: Keep M9's gate test testing the gates**

`test_routing_writes_each_personal_signal_once_defers_on_a_full_notebook_and_honours_dismissal_and_off` expects "The user leads the Monday stand-up." to land `active` under `auto`. Its use case still holds: the gates decide once the hold is lifted. So the expected outcome stays, and the test pins the hold off for that block. Add one line before its `auto` block (M11's `set_mode("u1", "auto")`):

```python
    monkeypatch.setattr(personal_capture, "AUTO_APPLY_HELD", False)
```

with `from src.corporate_memory import personal_capture` at the top of the test.

- [ ] **Step 5: Run the capture tests**

Run: `.venv/bin/pytest tests/db_pg/test_personal_capture_pg.py -q -m pg`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/corporate_memory/personal_capture.py tests/db_pg/test_personal_capture_pg.py
git commit -m "feat(memory): hold automatic capture to waiting in one constant the page can read"
```

### Task 2: The person's note routes

**Files:**
- Modify: `app/api/me_memory.py`:
  - `personal_notebook` (`:92-103`) splits into `personal_reader`;
  - `list_notes` (`:196-211`, as M13 Tasks 6 and 7 left it) gains `q` and `limit`;
  - `remove_note` (`:233-249`) gains `erase`;
  - new `GET` and `PATCH /notes/{memory_id}`.
- Modify: `app/api/agents_admin.py::list_agent_memories` (as M11 left it; the `shared` filter)
- Test: `tests/db_pg/test_me_memory_notes_pg.py` (one new test; the three existing tests pass unchanged)
- Test: `tests/test_agent_memory_admin_api.py` (one new test, exception 2: a caller's private note never reaches the owner's lessons list)

**Interfaces:**
- Consumes:
  - from M11: `MemoryReader.notebook_of_user`; `memory_notes_repo()` with `get`, `list`, `approve`, `update_content -> bool`, `archive`, `restore -> bool` and `erase`, each with `reader=`; `user_memory.personal_mode(user_id)`; `_in_budget_ids(reader)`;
  - from M13: `MemoryRow`, `MemoryListResponse`, `_serialize_memory(row, in_budget_ids, *, promotion=None, organization_statement=None)`, `_promotion_out`, `_PROMOTION_REFUSALS` and `_refuse_note_text` (`app/api/agents_admin.py`); `memory_item_links_repo().latest_for_items`; `organization_statements_for`; `promotion.promote_note`, `promotion.promotion_available` and `explicit_capture.SuggestRefused`;
  - from M9: `memory_signals_repo().record_personal_decline(owner_user_id=, content_hash=)` and `personal_capture.content_hash`.
- Produces, in `app/api/me_memory.py`:
  - `personal_reader(user: dict[str, Any]) -> MemoryReader`, which raises `MemoryWriteRefused(404, "memory_unavailable")` or `MemoryWriteRefused(403, "chat_not_granted")`;
  - `class NoteRow(MemoryRow)` with `agent_id: str | None = None`, and `class NoteListResponse(MemoryListResponse)` with `data: list[NoteRow]`;
  - `class NoteActionRequest` (`action: Literal["approve", "edit", "archive", "restore", "promote"]`, `content: str | None = None`);
  - `apply_note_action(*, user: dict[str, Any], reader: MemoryReader, note: dict[str, Any], action: str, content: str | None) -> None` and `erase_note(*, user_id: str, reader: MemoryReader, note: dict[str, Any]) -> None`, both raising `MemoryWriteRefused`;
  - the routes:
    - `GET /api/me/memory/notes?q=&status=&limit=` → `NoteListResponse` (with M13's `can_suggest`, `promotion` and `organization_statement`);
    - `GET /api/me/memory/notes/{memory_id}` → `NoteRow`;
    - `PATCH /api/me/memory/notes/{memory_id}` → `NoteRow`;
    - `DELETE /api/me/memory/notes/{memory_id}?erase=` → `204`.
  - in `app/api/agents_admin.py`: `GET /api/v1/agents/{agent_id}/memories?status=&shared=` — with `shared=true`, every reader (owner or admin) reads with M11's `MemoryReader.agent_shared(agent_id)`; without it, M11's `notebook_reader` as before.

Refusals, all in today's `{"detail": {"code", "message"}}` shape:

| Code | Status | When |
|---|---|---|
| `memory_not_found` | 404 | not the caller's note, or no such note |
| `memory_suggested` | 409 | any action on a note already suggested for everyone (the M5a path) |
| `memory_writes_disabled` | 403 | `approve` while the person's setting is `off` |
| `memory_not_pending` | 409 | `approve` with `content` on a note that is not waiting |
| `content_required` / `content_not_allowed` | 400 | `edit` or `promote` without text / text with `archive` or `restore` |
| `memory_not_active` | 409 | `edit` on a note not in use (and `promote`, from `promote_note`) |
| `memory_not_archived` / `memory_superseded` | 409 | `restore` on a note not removed / one a newer note replaced |
| `memory_active` | 409 | `erase=true` on a note in use |
| `promotion_pending`, `empty_statement`, `statement_too_long`, `memory_rate_limited`, `organization_scope_unavailable` | 409 / 400 / 413 / 429 / 501 | from `promote_note`, with M13's `_PROMOTION_REFUSALS` messages |

- [ ] **Step 1: Write the failing test** (basic coverage of the new routes: main use, refusal and boundary; exception 2 for the other person's note and the sandbox credential)

Append to `tests/db_pg/test_me_memory_notes_pg.py`:

```python
def _note(owner: str, content: str, status: str = "pending") -> str:
    from src.repositories import memory_notes_repo

    note_id = str(uuid.uuid4())
    memory_notes_repo().create(
        id=note_id,
        scope=f"user:{owner}",
        content=content,
        status=status,
        created_by=owner,
        origin="stated",
        reason=None,
        replaces_id=None,
        source_session_id=None,
        source_turn_id=None,
        source_message_id=None,
    )
    return note_id


def test_a_person_curates_their_own_notes_and_reaches_nobody_elses(laptop):
    from app.auth.jwt import create_access_token
    from src.repositories import user_memory_settings_repo

    client, headers = laptop["client"], laptop["headers"]
    mine = _note("admin1", "Prefers weekly figures.")
    saved = client.patch(
        f"/api/me/memory/notes/{mine}",
        json={"action": "approve", "content": "Prefers weekly figures, in EUR."},
        headers=headers,
    )
    assert (saved.status_code, saved.json()["status"], saved.json()["content"]) == (
        200,
        "active",
        "Prefers weekly figures, in EUR.",
    )
    assert client.get(f"/api/me/memory/notes/{mine}", headers=headers).json()["id"] == mine
    found = client.get("/api/me/memory/notes", params={"q": "WEEKLY", "limit": 1}, headers=headers).json()
    assert [row["id"] for row in found["data"]] == [mine]

    in_use = client.delete(f"/api/me/memory/notes/{mine}", params={"erase": "true"}, headers=headers)
    assert (in_use.status_code, in_use.json()["detail"]["code"]) == (409, "memory_active")
    removed = client.patch(f"/api/me/memory/notes/{mine}", json={"action": "archive"}, headers=headers)
    assert removed.json()["status"] == "archived"
    assert client.delete(f"/api/me/memory/notes/{mine}", params={"erase": "true"}, headers=headers).status_code == 204
    assert client.get(f"/api/me/memory/notes/{mine}", headers=headers).status_code == 404

    theirs = _note("someone-else", "Lives in Brno.")
    for response in (
        client.get(f"/api/me/memory/notes/{theirs}", headers=headers),
        client.patch(f"/api/me/memory/notes/{theirs}", json={"action": "approve"}, headers=headers),
        client.delete(f"/api/me/memory/notes/{theirs}", params={"erase": "true"}, headers=headers),
    ):
        assert (response.status_code, response.json()["detail"]["code"]) == (404, "memory_not_found")

    user_memory_settings_repo().set_mode("admin1", "off")
    waiting = _note("admin1", "Answers in Czech.")
    refused = client.patch(f"/api/me/memory/notes/{waiting}", json={"action": "approve"}, headers=headers)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "memory_writes_disabled")
    assert client.patch(f"/api/me/memory/notes/{waiting}", json={"action": "archive"}, headers=headers).status_code == 200

    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "s1"})
    blocked = client.patch(
        f"/api/me/memory/notes/{waiting}",
        json={"action": "restore"},
        headers={"Authorization": f"Bearer {sandbox}"},
    )
    assert (blocked.status_code, blocked.json()["detail"]["code"]) == (403, "sandbox_credential_not_allowed")
```

`someone-else` needs no user row: `memory_items` holds no foreign key to `users`. If M11 added one, create the user with `users_repo().create(id="someone-else", email="else@example.com", name="Else")` first.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py -q -k curates_their_own`
Expected: FAIL with `405 Method Not Allowed` on the first `PATCH`.

- [ ] **Step 3: Implement the reader and the rows**

In `app/api/me_memory.py`, extend the imports:

```python
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.api.agents_admin import (
    _PROMOTION_REFUSALS,
    MemoryListResponse,
    MemoryRow,
    _in_budget_ids,
    _promotion_out,
    _refuse_note_text,
    _serialize_memory,
)
from src.corporate_memory import promotion as promotion_service
from src.corporate_memory.explicit_capture import SuggestRefused
from src.corporate_memory.note_context import organization_statements_for
from src.corporate_memory.scope import MemoryReader
from src.repositories import (
    agents_repo,
    client_sessions_repo,
    memory_item_links_repo,
    memory_notes_repo,
    memory_signals_repo,
)
```

Drop `agent_memories_repo` from the imports if M11 left it. Add the new hints to `_HINTS`:

```python
    "memory_active": "This note is in use. Remove it first (agnes memory notes remove <id>), then delete it",
    "memory_not_pending": "Only a note waiting for you can be saved with edited text",
    "memory_not_active": "Only a note in use can be edited or suggested for everyone",
    "memory_not_archived": "Only a removed note can be restored",
    "memory_superseded": "A newer note replaced this one; edit that note instead",
    "content_required": "This action needs the text: the new wording, or the statement for everyone",
    "content_not_allowed": "Text can only be sent with approve, edit or promote",
    "memory_writes_disabled": "Remember things about me is off; turn it on to save notes",
```

Then:

```python
class NoteRow(MemoryRow):
    agent_id: str | None = None


class NoteListResponse(MemoryListResponse):
    data: list[NoteRow]


class NoteActionRequest(BaseModel):
    action: Literal["approve", "edit", "archive", "restore", "promote"]
    content: str | None = None


def personal_reader(user: dict[str, Any]) -> MemoryReader:
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    if not user_memory.chat_user_memory_available():
        raise MemoryWriteRefused(404, "memory_unavailable", _HINTS["memory_unavailable"])
    user_id = str(user["id"])
    if not can_access(user_id, ResourceType.CHAT.value, "chat", None):
        raise MemoryWriteRefused(403, "chat_not_granted", _HINTS["chat_not_granted"])
    return MemoryReader.notebook_of_user(user_id)


def personal_notebook(user: dict[str, Any]) -> dict[str, Any]:
    personal_reader(user)
    return agents_repo().get_or_create_default(str(user["id"]))


def _note_rows(user: dict[str, Any], reader: MemoryReader, rows: list[dict[str, Any]]) -> list[NoteRow]:
    in_budget = _in_budget_ids(reader)
    links = memory_item_links_repo().latest_for_items([row["id"] for row in rows], reader=reader)
    statements = organization_statements_for(rows, user)
    return [
        NoteRow(
            **_serialize_memory(
                row,
                in_budget,
                promotion=_promotion_out(links.get(row["id"])),
                organization_statement=statements.get(row["id"]),
            )
        )
        for row in rows
    ]


def _own_note(memory_id: str, reader: MemoryReader) -> dict[str, Any]:
    row = memory_notes_repo().get(memory_id, reader=reader)
    if row is None:
        raise MemoryWriteRefused(404, "memory_not_found", _HINTS["memory_not_found"])
    return row


def _audit_note(user_id: str, action: str, memory_id: str, **params: Any) -> None:
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"user:{user_id}",
        params={"memory_id": memory_id, "surface": "me", **params},
        result="success",
    )
```

`_note_rows` is the one place a person's rows are serialized. It carries over exactly what M13 Tasks 6 and 7 put into `list_notes`: the link state through `latest_for_items` and `_promotion_out`, and the conflict card through `organization_statements_for`. So `GET` of one note, `PATCH` and the list all answer the same row.

`personal_notebook` loses its `create=` keyword. Run `git grep -n "personal_notebook(" -- app src`; `write_personal_note` and Task 2's `promote` branch are its callers, and both want the default agent created.

`NoteRow` keeps every `MemoryRow` field: M9's `added_automatically`, and M13's `promotion` and `organization_statement`. Only `agent_id` becomes optional: personal memory no longer needs a default agent (spec §4.1), and M11's rows resolve it to `None` for a person who has none.

- [ ] **Step 4: Implement the actions and the routes**

```python
def apply_note_action(
    *, user: dict[str, Any], reader: MemoryReader, note: dict[str, Any], action: str, content: str | None
) -> None:
    from app.api.agent_memory import current_memory_config

    user_id = str(user["id"])
    repo = memory_notes_repo()
    status = note["status"]
    if status == "suggested":
        raise MemoryWriteRefused(409, "memory_suggested", _HINTS["memory_suggested"])
    if content is not None and action not in ("approve", "edit", "promote"):
        raise MemoryWriteRefused(400, "content_not_allowed", _HINTS["content_not_allowed"])
    if content is None and action in ("edit", "promote"):
        raise MemoryWriteRefused(400, "content_required", _HINTS["content_required"])
    if content is not None and action != "promote":
        _refuse_note_text(content)
    params: dict[str, Any] = {}
    if action == "promote":
        try:
            promotion_service.promote_note(
                agent=personal_notebook(user),
                note_id=note["id"],
                user_id=user_id,
                statement=content,
                cfg=current_memory_config(),
            )
        except SuggestRefused as exc:
            raise MemoryWriteRefused(exc.status_code, exc.code, _PROMOTION_REFUSALS[exc.code]) from exc
        params = {"statement_length": len(content.strip())}
    elif action == "approve":
        if user_memory.personal_mode(user_id) == "off":
            raise MemoryWriteRefused(403, "memory_writes_disabled", _HINTS["memory_writes_disabled"])
        if content is not None and status != "pending":
            raise MemoryWriteRefused(409, "memory_not_pending", _HINTS["memory_not_pending"])
        repo.approve(note["id"], reader=reader, content=content)
        if content is not None:
            params = {"edited": True, "content_length": len(content)}
        if note.get("replaces_id"):
            params["replaces_id"] = note["replaces_id"]
    elif action == "edit":
        if status != "active" or not repo.update_content(note["id"], content, reader=reader):
            raise MemoryWriteRefused(409, "memory_not_active", _HINTS["memory_not_active"])
        params = {"content_length": len(content)}
    elif action == "restore":
        if status != "archived":
            raise MemoryWriteRefused(409, "memory_not_archived", _HINTS["memory_not_archived"])
        if not repo.restore(note["id"], reader=reader):
            raise MemoryWriteRefused(409, "memory_superseded", _HINTS["memory_superseded"])
    else:
        if status == "archived":
            return
        repo.archive(note["id"], reader=reader)
    _audit_note(user_id, f"agent.memory.{action}", note["id"], **params)


def erase_note(*, user_id: str, reader: MemoryReader, note: dict[str, Any]) -> None:
    from src.corporate_memory.personal_capture import content_hash

    if note["status"] == "active":
        raise MemoryWriteRefused(409, "memory_active", _HINTS["memory_active"])
    if note["status"] == "pending":
        memory_signals_repo().record_personal_decline(
            owner_user_id=user_id, content_hash=content_hash(str(note.get("content") or ""))
        )
    memory_notes_repo().erase(note["id"], reader=reader)
    _audit_note(user_id, "agent.memory.delete", note["id"])
```

Notes on these two functions:
- **`promote` is M13's operation, not a second one.** `promote_note` owns every check: availability, statement length, the hourly cap, the note being active, and a pending link. Its refusals reach the person with the façade's messages.
  - The audit row matches the façade's: `statement_length` and no link or signal id (Ruling 3).
  - `_refuse_note_text` is not applied to the statement: `promote_note` caps it at `MAX_STATEMENT_CHARS` itself.
- **Archive and approve keep today's quirks.** An archive of a removed note is a silent no-op, as `remove_note` is today (`:246-247`). An approve with no text on a note that is not waiting is a 200 no-op, as on the façade.
- **Audit actions.** They stay under the catalogued `agent.memory.` prefix (`src/audit_events.py:3152`, and M13's `agent.memory.promote`). The chat line and the façade write the same actions for the same note ids, and `surface` tells the person's routes apart.
- **Erasing a waiting note records a decline,** as the façade's `DELETE` does since M9, so automatic capture does not propose it again. M11's `erase` deletes the note's link rows: "erasing the personal item deletes its link rows and nothing else" (§9).
- **Errors from `_refuse_note_text`.** It raises the façade's `HTTPException` (400 `empty_content`, 413 `memory_too_large`), which passes through unchanged.

The routes:

```python
@router.get("/notes", response_model=NoteListResponse)
def list_notes(
    q: str | None = Query(None, max_length=200),
    status: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    user: dict = Depends(current_user),
) -> dict[str, Any]:
    """Your own Memory Notes, newest first: the notes your conversations use. `status` keeps one of `pending` (Waiting for you), `active`, `archived` or `suggested`; `q` keeps the notes whose text contains it; `limit` caps the list, and `has_more` says more matched. `can_suggest` says whether a note in use can be suggested for everyone here."""
    try:
        reader = personal_reader(user)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    rows = memory_notes_repo().list(reader=reader, status=status)
    if q:
        needle = q.casefold()
        rows = [row for row in rows if needle in str(row.get("content") or "").casefold()]
    return {
        "data": _note_rows(user, reader, rows[:limit]),
        "has_more": len(rows) > limit,
        "next_cursor": None,
        "can_suggest": promotion_service.promotion_available(),
    }


@router.get("/notes/{memory_id}", response_model=NoteRow)
def get_note(memory_id: str, user: dict = Depends(current_user)) -> NoteRow:
    """One of your notes. A note that is not yours answers `404 memory_not_found`, as one that does not exist."""
    try:
        reader = personal_reader(user)
        return _note_rows(user, reader, [_own_note(memory_id, reader)])[0]
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc


@router.patch("/notes/{memory_id}", response_model=NoteRow)
def act_on_note(memory_id: str, body: NoteActionRequest, user: dict = Depends(current_user)) -> NoteRow:
    """Decide on one of your notes: `approve` one waiting for you (send `content` to edit it first), `edit` one in use, `archive` one (take it out of use), `restore` a removed one, or `promote` one in use (`content` is the statement for everyone; only it goes to reviewers, and the note stays). With Remember things about me off, `approve` is refused with `403 memory_writes_disabled`."""
    try:
        reader = personal_reader(user)
        note = _own_note(memory_id, reader)
        apply_note_action(user=user, reader=reader, note=note, action=body.action, content=body.content)
        return _note_rows(user, reader, [_own_note(memory_id, reader)])[0]
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc


@router.delete("/notes/{memory_id}", status_code=204)
def remove_note(memory_id: str, erase: bool = Query(False), user: dict = Depends(current_user)) -> Response:
    """Take one of your notes out of use: it moves to Removed, where Restore brings it back. With `erase=true`, delete a note that is not in use for good, with its history and the signals it came from (`409 memory_active` for a note in use: remove it first)."""
    try:
        reader = personal_reader(user)
        note = _own_note(memory_id, reader)
        if erase:
            erase_note(user_id=str(user["id"]), reader=reader, note=note)
        else:
            apply_note_action(user=user, reader=reader, note=note, action="archive", content=None)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    return Response(status_code=204)
```

`remove_note` without `erase` behaves as it does today: `409 memory_suggested` comes from `apply_note_action`, and a second removal keeps the first `archived_at`. So `test_a_laptop_token_saves_an_active_note_with_its_session_and_takes_it_back` passes unchanged.

- [ ] **Step 4b: The façade's `shared` filter, test first**

*Your agents* (Task 8) lists an owner's agents' lessons through the façade. M11's `notebook_reader` gives the owner `notebook_of_agent(agent_id)`, which admits the callers' `agent:<id>/user:*` notes, so without a filter the page would fetch a caller's private notes. Append to `tests/test_agent_memory_admin_api.py`, using M11's `client_with_owner_and_admin` fixture (its named agent holds one shared note, `shared_note_id`, and one note written by another caller):

```python
def test_an_owners_shared_list_leaves_out_every_callers_private_note(client_with_owner_and_admin):
    world = client_with_owner_and_admin
    url = f"/api/v1/agents/{world.named_agent_id}/memories"
    everything = world.client.get(url, headers=world.owner_headers).json()["data"]
    assert world.shared_note_id in {note["id"] for note in everything}
    assert len(everything) > 1
    shared = world.client.get(url, params={"shared": "true"}, headers=world.owner_headers)
    assert shared.status_code == 200
    assert {note["id"] for note in shared.json()["data"]} == {world.shared_note_id}
```

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py -q -k shared_list`
Expected: FAIL: the unknown query parameter is ignored and the caller's note is listed.

In `app/api/agents_admin.py::list_agent_memories`, as M11 left it, add the parameter after `status` and pick the reader from it:

```python
    shared: bool | None = None,
```

```python
    reader = MemoryReader.agent_shared(agent_id) if shared else notebook_reader(agent, str(user["id"]))
```

replacing the line where M11 computes the reader (keep M11's admin branch for the unfiltered read: an admin who is not the owner already gets `agent_shared`). Give the route's docstring the sentence `With shared=true, only the agent's own notes are listed, never a note a caller's conversation wrote for that caller.` On a person's default agent, `shared=true` lists nothing: `agent_shared` admits no `user:<owner>` note.

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py -q`
Expected: PASS, the new test and every existing one.

Regenerate the OpenAPI snapshot and the web types now, so Task 8's `query: { status: 'pending', shared: true }` type-checks:

Run: `make update-openapi-snapshot`
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` both gain the `shared` query parameter on `GET /api/v1/agents/{agent_id}/memories`.

- [ ] **Step 5: Run the file**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py tests/test_agent_memory_admin_api.py -q`
Expected: PASS, the new tests and the existing ones unchanged.

- [ ] **Step 6: Commit**

```bash
git add app/api/me_memory.py app/api/agents_admin.py tests/db_pg/test_me_memory_notes_pg.py tests/test_agent_memory_admin_api.py tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "feat(memory): a person approves, edits, removes, restores, erases and promotes their notes through /api/me/memory/notes"
```

### Task 3: Settings, the promotion draft, and the promotion

**Files:**
- Modify: `app/api/me_memory.py` (`/settings`, `/notes/{memory_id}/promotion-draft`)
- Test: `tests/db_pg/test_me_memory_notes_pg.py` (one new test)

**Interfaces:**
- Consumes:
  - Task 1's `automatic_capture_state()`;
  - M11's `user_memory_settings_repo().get_mode(user_id) -> str` and `.set_mode(user_id, mode) -> None`;
  - `src.corporate_memory.delivery.delivery_enabled()`; from M12, `app.instance_config.get_memory_rules_budget()` and `PERSONAL`, `CHARS_PER_TOKEN` (`src/corporate_memory/allocation.py`); from M9a, `agent_capture.agent_capture_on()`;
  - from M13: `PromotionDraftOut`, `_PROMOTION_REFUSALS`, `promotion.draft_statement` and `promotion.promotion_available`, and the scripted-extractor test pattern of `tests/db_pg/test_memory_promotion_route_pg.py`.
- Produces:
  - `class MemorySettingsOut`: `mode: Literal["off", "propose", "auto"] | None`, `personal_available: bool`, `organisation_available: bool`, `agent_lessons_available: bool` (corporate memory, agent profiles and `agent_memory_capture` on), `automatic_capture: Literal["off", "held", "gated"]`, `budget_chars: int`;
  - `class MemorySettingsIn` (`mode: Literal["off", "propose", "auto"]`);
  - the routes:
    - `GET /api/me/memory/settings` → `MemorySettingsOut`;
    - `PUT /api/me/memory/settings` → `MemorySettingsOut`;
    - `POST /api/me/memory/notes/{memory_id}/promotion-draft` → M13's `PromotionDraftOut`.
  - the audit action `memory.settings_change` (Task 4 registers it).

- [ ] **Step 1: Write the failing test** (basic coverage: main use, refusal and boundary; exception 2 for the audit row of a promotion and the connector credential)

```python
class _Draft:
    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return {"statement": "The Monday stand-up is led by the analytics team."}


def test_the_settings_say_what_each_choice_does_and_a_note_in_use_is_promoted_without_a_trail_back(
    laptop, monkeypatch
):
    import sqlalchemy as sa

    from app.auth.jwt import create_access_token
    from src.corporate_memory import personal_capture, promotion
    from src.db_pg import get_engine

    client, headers = laptop["client"], laptop["headers"]
    monkeypatch.setattr(personal_capture, "personal_capture_on", lambda: True)
    monkeypatch.setattr(promotion, "promotion_available", lambda: True)
    monkeypatch.setattr(promotion, "_enqueue_improvement", lambda: True)
    monkeypatch.setattr(promotion, "build_memory_extractor", lambda: _Draft())

    settings = client.get("/api/me/memory/settings", headers=headers).json()
    assert (settings["mode"], settings["personal_available"], settings["automatic_capture"]) == (
        "propose",
        True,
        "held",
    )
    assert client.put("/api/me/memory/settings", json={"mode": "auto"}, headers=headers).json()["mode"] == "auto"
    assert client.put("/api/me/memory/settings", json={"mode": "always"}, headers=headers).status_code == 422
    connector = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "mcp-oauth"})
    blocked = client.put(
        "/api/me/memory/settings", json={"mode": "off"}, headers={"Authorization": f"Bearer {connector}"}
    )
    assert (blocked.status_code, blocked.json()["detail"]["code"]) == (403, "sandbox_credential_not_allowed")

    note = _note("admin1", "I lead the Monday stand-up.")
    early = client.post(f"/api/me/memory/notes/{note}/promotion-draft", headers=headers)
    assert (early.status_code, early.json()["detail"]["code"]) == (409, "memory_not_active")
    client.patch(f"/api/me/memory/notes/{note}", json={"action": "approve"}, headers=headers)
    draft = client.post(f"/api/me/memory/notes/{note}/promotion-draft", headers=headers).json()
    assert (draft["drafted"], draft["statement"]) == (True, "The Monday stand-up is led by the analytics team.")

    sent = client.patch(
        f"/api/me/memory/notes/{note}", json={"action": "promote", "content": draft["statement"]}, headers=headers
    )
    assert (sent.status_code, sent.json()["status"], sent.json()["promotion"]["status"]) == (200, "active", "submitted")
    again = client.patch(
        f"/api/me/memory/notes/{note}", json={"action": "promote", "content": draft["statement"]}, headers=headers
    )
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "promotion_pending")

    with get_engine().connect() as conn:
        params = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'agent.memory.promote'")
        ).scalar_one()
    assert set(params) == {"memory_id", "surface", "statement_length"}
```

The stubbed collaborators follow M13's own route test:
- **`build_memory_extractor`** is the LLM client (M13: "Tests use scripted extractors").
- **`_enqueue_improvement`** keeps the worker queue out.
- **`promotion_available`** stands in for corporate memory and session analysis, which the `laptop` fixture does not configure.

Before you rely on the last query, check two things in `src/db_pg.py`: the audit table's name, and whether its parameters column is `params` (JSON). Use the real names.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py -q -k settings_say`
Expected: FAIL with `404` on `GET /api/me/memory/settings`.

- [ ] **Step 3: Implement**

```python
class MemorySettingsOut(BaseModel):
    mode: Literal["off", "propose", "auto"] | None
    personal_available: bool
    organisation_available: bool
    agent_lessons_available: bool
    automatic_capture: Literal["off", "held", "gated"]
    budget_chars: int


class MemorySettingsIn(BaseModel):
    mode: Literal["off", "propose", "auto"]


def _settings(user: dict[str, Any]) -> MemorySettingsOut:
    from app.instance_config import get_memory_rules_budget
    from src.corporate_memory.agent_capture import agent_capture_on
    from src.corporate_memory.allocation import CHARS_PER_TOKEN, PERSONAL
    from src.corporate_memory.delivery import delivery_enabled
    from src.corporate_memory.personal_capture import automatic_capture_state

    try:
        personal_reader(user)
        mode = user_memory_settings_repo().get_mode(str(user["id"]))
    except MemoryWriteRefused:
        mode = None
    return MemorySettingsOut(
        mode=mode,
        personal_available=mode is not None,
        organisation_available=delivery_enabled(),
        agent_lessons_available=agent_capture_on(),
        automatic_capture=automatic_capture_state() if mode is not None else "off",
        budget_chars=get_memory_rules_budget().quota(PERSONAL) * CHARS_PER_TOKEN,
    )


@router.get("/settings", response_model=MemorySettingsOut)
def get_settings(user: dict = Depends(current_user)) -> MemorySettingsOut:
    """What Agnes may remember about you, and what each choice does on this instance. `mode` is `off`, `propose` (Agnes asks first) or `auto` (what you tell it is saved at once), and null where personal memory is not available to you. `automatic_capture` says what happens to notes Agnes finds in your finished conversations: `off` (it does not look), `held` (every one waits for you, whatever you chose) or `gated` (under `auto`, a note about you in your own words is saved at once; anything else waits)."""
    return _settings(user)


@router.put("/settings", response_model=MemorySettingsOut)
def put_settings(body: MemorySettingsIn, user: dict = Depends(current_user)) -> MemorySettingsOut:
    """Choose what Agnes may remember about you: `off`, `propose` or `auto`."""
    try:
        personal_reader(user)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    user_id = str(user["id"])
    before = user_memory_settings_repo().get_mode(user_id)
    user_memory_settings_repo().set_mode(user_id, body.mode)
    log_safe(
        user_id=user_id,
        action="memory.settings_change",
        resource=f"user:{user_id}",
        params={"from": before, "to": body.mode},
        result="success",
    )
    return _settings(user)


@router.post("/notes/{memory_id}/promotion-draft", response_model=PromotionDraftOut)
def draft_note_promotion(memory_id: str, user: dict = Depends(current_user)) -> dict[str, Any]:
    """Draft the statement for everyone that one of your notes in use leads to, for you to edit before you promote it. The draft is not stored."""
    try:
        reader = personal_reader(user)
        note = _own_note(memory_id, reader)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    if note["status"] != "active":
        raise _err(MemoryWriteRefused(409, "memory_not_active", _PROMOTION_REFUSALS["memory_not_active"]))
    if not promotion_service.promotion_available():
        raise _err(
            MemoryWriteRefused(501, "organization_scope_unavailable", _PROMOTION_REFUSALS["organization_scope_unavailable"])
        )
    draft = promotion_service.draft_statement(note["content"], user_id=str(user["id"]))
    _audit_note(str(user["id"]), "agent.memory.promotion_draft", memory_id, drafted=draft.drafted)
    return {
        "statement": draft.statement,
        "drafted": draft.drafted,
        "pii_findings": draft.pii_findings,
        "directive_findings": draft.directive_findings,
    }
```

Import `PromotionDraftOut` from `app.api.agents_admin`, and `user_memory_settings_repo` from `src.repositories`.

The draft route mirrors M13's façade draft (Task 6, Step 5) check for check: a note in use, `promotion_available()`, then `draft_statement`. It is a plain `def`, so FastAPI runs the model call in its threadpool. The promotion itself is Task 2's `promote` action.

- [ ] **Step 4: Run the file**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/me_memory.py tests/db_pg/test_me_memory_notes_pg.py
git commit -m "feat(memory): the person's memory setting and the promotion draft at /api/me/memory"
```

### Task 4: The sync-map surfaces for the new routes

**Files:**
- Modify: `src/audit_events.py` (catalogue `memory.settings_change`, beside M13's `agent.memory.promote`)
- Modify: `src/audit_posture.py`:
  - `POSTURE` beside `:372-373`;
  - `READ_POSTURE` beside `:1425`.
- Modify: `tests/test_documentation_api_triple_surface.py`:
  - the `_EXEMPT` reason for `/api/me/memory/notes/{memory_id}` (`:1216-1220`);
  - two new `_EXEMPT` entries.
- Modify: `docs/api-reference.md` (the `/api/me/memory/notes` section at `:9073-9086`)
- Regenerate: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`

No new test: the guards below are the check.

- [ ] **Step 1: Audit catalogue and posture**

`src/audit_events.py`:

```python
    "memory.settings_change": AuditEvent(
        "memory.settings_change", "mutation", "A person changed what Agnes may remember about them."
    ),
```

`src/audit_posture.py`, `POSTURE`. The draft sits in the map where M13 put the façade's draft route:

```python
    "PATCH /api/me/memory/notes/{memory_id}": "agent.memory.dynamic",
    "PUT /api/me/memory/settings": "memory.settings_change",
    "POST /api/me/memory/notes/{memory_id}/promotion-draft": "agent.memory.promotion_draft",
```

`READ_POSTURE`:

```python
    "GET /api/me/memory/notes/{memory_id}": "agent.memory.list",
    "GET /api/me/memory/settings": "exempt:self",
```

The existing `"DELETE /api/me/memory/notes/{memory_id}": "agent.memory.archive"` stays: it is the fallback action, and both branches write their own row.

- [ ] **Step 2: Triple-surface classification**

In `_EXEMPT`, replace the reason for `/api/me/memory/notes/{memory_id}` and add the two new paths:

```python
    "/api/me/memory/notes/{memory_id}": (
        "reading, deciding on, removing, erasing and promoting one of your notes is the person's own curation, "
        "reached by `agnes memory notes show|approve|edit|remove|restore|delete|suggest --from`; no MCP tool lists, "
        "edits or removes memory, as the memory rebuild ruled (an agent never curates its own memory), which is also "
        "why `GET /api/me/memory/notes` has only `agnes memory notes list` while `remember` covers the POST"
    ),
    "/api/me/memory/notes/{memory_id}/promotion-draft": (
        "drafting a note's statement for everyone is the first step of the person's own promotion, reached by "
        "`agnes memory notes suggest --from <id>`; a promotion is the one path from a personal scope to review, "
        "so it stays a person's step, as M13 ruled for the agent notebook's draft route"
    ),
    "/api/me/memory/settings": (
        "the person's consent to being remembered, reached by `agnes memory settings`; an agent must never be able "
        "to turn up what it may keep about the person it works for, so there is no MCP tool"
    ),
```

- [ ] **Step 3: The API reference**

Replace the body of `### /api/me/memory/notes …` in `docs/api-reference.md` (`:9073-9086`). Rename the heading to `### /api/me/memory — what Agnes remembers about you`, and keep the shipped text of `POST` verbatim. The body:

```markdown
The person's own Memory Notes and setting, for the page **What Agnes remembers** and `agnes memory`.
Every route takes the person's session or a personal access token, and refuses a chat sandbox, a
connector token or an agent token (`403 sandbox_credential_not_allowed`). A note that is not the
caller's answers `404 memory_not_found`, the same as one that does not exist.

`GET /api/me/memory/notes?q=&status=&limit=` — `200 {data: [<note row>], has_more, next_cursor: null,
can_suggest}`, newest first. A note row has the shape of `GET /api/v1/agents/{agent_id}/memories`
(with `promotion` and `organization_statement` when set) plus `client` and `client_session_id`;
`agent_id` is null for a person without a default agent. `status` keeps `pending` (Waiting for you),
`active`, `archived` or `suggested`; `q` keeps notes whose text contains it; `limit` is 1-500
(default 200).

`GET /api/me/memory/notes/{memory_id}` — `200 <note row>`.

`POST /api/me/memory/notes` — (the shipped paragraph, unchanged)

`PATCH /api/me/memory/notes/{memory_id}` — `{action: "approve" | "edit" | "archive" | "restore" |
"promote", content?}` → `200 <note row>`. `approve` saves a note waiting for you, with `content`
edited first (`409 memory_not_pending` with text on a note not waiting; `403 memory_writes_disabled`
while the setting is `off`); `edit` changes a note in use (`400 content_required`, `409
memory_not_active`); `archive` takes a note out of use (a removed one is left as it is); `restore`
brings a removed one back (`409 memory_not_archived`, `409 memory_superseded`); `promote` suggests
the statement in `content` for everyone from a note in use, with the refusals of the agent
notebook's `promote` action (`409 promotion_pending`, `413 statement_too_long`, `429
memory_rate_limited`, `501 organization_scope_unavailable`): only the statement goes to reviewers,
and the note stays. `409 memory_suggested` for a note already suggested for everyone.

`DELETE /api/me/memory/notes/{memory_id}` — `204`: the note moves to Removed; Restore brings it back.
`?erase=true` instead deletes a note that is not in use for good, with every revision, its usage rows,
its promotion links and the personal signals it came from (`409 memory_active` for a note in use:
remove it first); erasing a note that was waiting also stops automatic capture proposing it again.

`POST /api/me/memory/notes/{memory_id}/promotion-draft` — `200 {statement, drafted, pii_findings,
directive_findings}`: a statement for everyone drafted from a note in use; nothing is stored. `409
memory_not_active`, `501 organization_scope_unavailable`.

`GET /api/me/memory/settings` — `200 {mode, personal_available, organisation_available,
agent_lessons_available, automatic_capture, budget_chars}`. `agent_lessons_available` says whether
your agents' lessons can wait for you (corporate memory, agent profiles and agent lesson capture on). `mode` is `off`, `propose` or `auto`, null where personal memory
is not available to the caller. `automatic_capture` is `off` (no automatic capture on this
instance), `held` (everything it finds waits for the person, whatever `mode`) or `gated` (under
`auto`, a note about the person in their own words is saved at once). `PUT` with `{mode}` → the same
body; audited as `memory.settings_change`.

CLI: `agnes memory notes list|show|add|edit|approve|remove|restore|delete|suggest` and `agnes memory
settings`. MCP: the hosted `remember` tool writes notes; no tool lists, edits, removes or promotes
them, or changes the setting.
```

Update the path list under the section, which today lists only `:9085-9086`:

```markdown
- /api/me/memory/notes
- /api/me/memory/notes/{memory_id}
- /api/me/memory/notes/{memory_id}/promotion-draft
- /api/me/memory/settings
```

- [ ] **Step 4: Regenerate the OpenAPI snapshot and the web types together**

Run: `make update-openapi-snapshot`
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` both change, gaining `NoteRow`, `NoteListResponse`, `NoteActionRequest`, `MemorySettingsOut` and `MemorySettingsIn`. M13's `PromotionDraftOut` is reused.

- [ ] **Step 5: Run the guards**

Run: `.venv/bin/pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_declared_actions.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_user_visible_text_has_no_tracker_refs.py tests/test_api_design_rules.py tests/test_openapi_snapshot.py -q`
Expected: PASS. `test_new_endpoints_are_classified` is deselected from the default lanes for a new endpoint, so run it here by path.

- [ ] **Step 6: Commit**

```bash
git add src/audit_events.py src/audit_posture.py tests/test_documentation_api_triple_surface.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "docs(memory): audit posture, coverage classification and reference for the person's memory routes"
```

### Task 5: The CLI

**Files:**
- Modify: `cli/commands/memory_user.py`:
  - the `memory_app` help (`:8`);
  - `notes list` (`:151-169`);
  - new `show`, `edit`, `approve`, `restore`, `delete`, the hidden `archive`, `suggest --from`, and `agnes memory settings`.
- Modify: `cli/query_hints.py` (`memory_note_not_found_hint`, beside `memory_item_not_received_hint` at `:133`)
- Modify: `.claude/skills/agnes-conventions/references/command-ux.md` (two rows in *Server-only reads*)
- Test: `tests/db_pg/test_me_memory_notes_pg.py` (one new test, through the CLI)

**Interfaces:**
- Consumes: Tasks 2 and 3's routes, and `cli.client.api_patch` (`cli/client.py:611`). `suggest --from` follows M13's `agnes agent memory promote` (M13 Task 6, Step 7): draft, show, confirm, then the `promote` action.
- Produces:
  - `agnes memory notes list [TERM] [--status S] [--limit N] [--json]`
  - `agnes memory notes show ID [--json]`
  - `agnes memory notes edit ID TEXT [--json]`
  - `agnes memory notes approve ID [--content TEXT] [--json]`
  - `agnes memory notes remove ID [--json]` (unchanged), with `archive` as a hidden alias
  - `agnes memory notes restore ID [--json]`
  - `agnes memory notes delete ID [--yes] [--json]`
  - `agnes memory notes suggest [STATEMENT] [--from ID] [--yes] [--session S --client C] [--json]`
  - `agnes memory settings [--mode off|propose|auto] [--json]`
  - `memory_note_not_found_hint() -> str`

- [ ] **Step 1: Write the failing test** (basic coverage of the new commands: main use, refusal and boundary)

Append to `tests/db_pg/test_me_memory_notes_pg.py`. The bridge routes the CLI module's `api_*` helpers through the app, the way `tests/test_cli_api_parity.py::_patch_cli_to_testclient` (`:71`) does:

```python
def _bridge_cli(monkeypatch, laptop) -> None:
    import cli.commands.memory_user as cmd

    client, headers = laptop["client"], laptop["headers"]
    for verb in ("get", "post", "put", "patch", "delete"):
        call = getattr(client, verb)
        monkeypatch.setattr(
            cmd, f"api_{verb}", lambda path, *, _call=call, timeout=30.0, **kwargs: _call(path, headers=headers, **kwargs)
        )


def test_the_cli_saves_finds_removes_and_erases_a_note(laptop, monkeypatch):
    import json

    from typer.testing import CliRunner

    from cli.main import app

    _bridge_cli(monkeypatch, laptop)
    run = CliRunner().invoke
    note = _note("admin1", "Prefers weekly figures.")

    assert run(app, ["memory", "notes", "approve", note, "--content", "Prefers weekly figures in EUR."]).exit_code == 0
    listed = run(app, ["memory", "notes", "list", "weekly", "--json"])
    assert [row["id"] for row in json.loads(listed.stdout)["data"]] == [note]
    assert run(app, ["memory", "notes", "list", "weekly"]).stdout.rstrip().endswith("source: server")

    assert run(app, ["memory", "notes", "delete", note, "--yes"]).exit_code == 1
    assert run(app, ["memory", "notes", "archive", note]).exit_code == 0
    assert run(app, ["memory", "notes", "delete", note, "--yes"]).exit_code == 0
    gone = run(app, ["memory", "notes", "show", note])
    assert gone.exit_code == 1 and "agnes memory notes list" in gone.stderr

    assert run(app, ["memory", "notes", "suggest", "--yes", "Our fiscal year starts in July."]).exit_code == 2
    assert json.loads(run(app, ["memory", "settings", "--mode", "auto", "--json"]).stdout)["mode"] == "auto"
```

The `source: server` trailer and the hint are the command-UX standard's contract (origin labelled, "not found" points forward), not copy. `TestClient.delete` takes `params`, so the bridge passes `erase` through. `suggest --from` is covered by Task 3's route test; its CLI is the same draft-then-PATCH sequence M13's `agnes agent memory promote` runs.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py -q -k cli_saves`
Expected: FAIL with `No such command 'approve'`.

- [ ] **Step 3: Implement**

`cli/query_hints.py`:

```python
def memory_note_not_found_hint() -> str:
    return "Not one of your notes. List them: agnes memory notes list"
```

`cli/commands/memory_user.py`:

```python
import json as _json

import click
import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put, error_detail
from cli.query_hints import memory_item_not_received_hint, memory_note_not_found_hint

memory_app = typer.Typer(
    help="What Agnes remembers: your own notes, your setting and the organisation's items you receive",
    no_args_is_help=True,
)
```

Replace `_fail_note` and add the shared helpers:

```python
def _code(resp) -> str | None:
    try:
        detail = resp.json().get("detail")
    except ValueError:
        return None
    return detail.get("code") if isinstance(detail, dict) else None


def _fail_note(resp, what: str) -> None:
    reason = memory_note_not_found_hint() if _code(resp) == "memory_not_found" else error_detail(resp)
    typer.echo(f"Failed to {what}: {reason}", err=True)
    raise typer.Exit(1)


def _print_note(resp, what: str, as_json: bool) -> None:
    if resp.status_code != 200:
        _fail_note(resp, what)
    note = resp.json()
    typer.echo(_json.dumps(note, indent=2) if as_json else _note_line(note))


def _act(note_id: str, action: str, content: str | None, what: str, as_json: bool) -> None:
    payload = {"action": action} if content is None else {"action": action, "content": content}
    _print_note(api_patch(f"{_NOTES_PATH}/{note_id}", json=payload), what, as_json)
```

`notes list` (replacing `:151-169`; the `--json` body is the server's, unchanged):

```python
@notes_app.command("list")
def notes_list(
    term: str | None = typer.Argument(None, help="Keep only the notes whose text contains this"),
    status: str | None = typer.Option(None, "--status", help="pending, active, archived or suggested"),
    limit: int = typer.Option(200, "--limit", min=1, max=500),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your own Memory Notes, newest first. Server-only: notes live in the server's app state and `agnes pull` copies none."""
    params = {key: value for key, value in {"q": term, "status": status, "limit": limit}.items() if value is not None}
    resp = api_get(_NOTES_PATH, params=params)
    if resp.status_code != 200:
        _fail_note(resp, "list your notes")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    notes = data.get("data") or []
    if not notes:
        typer.echo("No note matches." if term or status else "Agnes remembers nothing about you yet.")
    for note in notes:
        typer.echo(_note_line(note))
    if data.get("has_more"):
        typer.echo(f"More notes match; raise --limit (now {limit}).")
    typer.echo("source: server")
```

The new note commands:

```python
@notes_app.command("show")
def notes_show(note_id: str = typer.Argument(..., help="Note id"), as_json: bool = typer.Option(False, "--json")):
    """Show one of your notes."""
    _print_note(api_get(f"{_NOTES_PATH}/{note_id}"), "show the note", as_json)


@notes_app.command("approve")
def notes_approve(
    note_id: str = typer.Argument(..., help="Id of a note waiting for you"),
    content: str | None = typer.Option(None, "--content", help="Save this text instead of the proposed one"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save a note waiting for you. It applies from your next conversation."""
    _act(note_id, "approve", content, "save the note", as_json)


@notes_app.command("edit")
def notes_edit(
    note_id: str = typer.Argument(..., help="Id of a note in use"),
    content: str = typer.Argument(..., help="The new text"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change the wording of a note in use."""
    _act(note_id, "edit", content, "edit the note", as_json)


@notes_app.command("restore")
def notes_restore(note_id: str = typer.Argument(..., help="Id of a removed note"), as_json: bool = typer.Option(False, "--json")):
    """Bring a removed note back into use."""
    _act(note_id, "restore", None, "restore the note", as_json)


@notes_app.command("archive", hidden=True)
def notes_archive(note_id: str = typer.Argument(..., help="Note id"), as_json: bool = typer.Option(False, "--json")):
    """Take a note out of use; the same as `remove`."""
    notes_remove(note_id, as_json)


@notes_app.command("delete")
def notes_delete(
    note_id: str = typer.Argument(..., help="Id of a note that is not in use"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Delete a note for good, with its history. A note in use is removed first: agnes memory notes remove <id>."""
    if as_json and not yes:
        typer.echo("Error: --json needs --yes, so nothing waits for an answer.", err=True)
        raise typer.Exit(2)
    if not yes and not typer.confirm(f"Delete note {_plain(note_id)} for good? It cannot be restored.", default=False):
        raise typer.Exit(1)
    resp = api_delete(f"{_NOTES_PATH}/{note_id}", params={"erase": "true"})
    if resp.status_code != 204:
        _fail_note(resp, "delete the note")
    typer.echo(_json.dumps({"id": note_id, "deleted": True}) if as_json else f"Deleted {_plain(note_id)} for good.")
```

`notes suggest` (replacing `:199-211`). Without `--from` it behaves exactly as today:

```python
@notes_app.command("suggest")
def notes_suggest(
    content: str | None = typer.Argument(None, help="A fact for everyone; with --from, the statement to submit"),
    from_note: str | None = typer.Option(None, "--from", help="Id of a note in use whose lesson you suggest for everyone"),
    yes: bool = typer.Option(False, "--yes", help="With --from and no statement: submit the drafted statement"),
    session: str | None = typer.Option(
        None, "--session", help="Client session id to record as the source. Default: the session this runs in"
    ),
    client: str | None = typer.Option(None, "--client", help="claude-code or codex, with --session"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Suggest a fact for everyone. A reviewer decides; nothing uses it until they approve it. With --from, only the statement leaves your notes, and your note stays."""
    if from_note is None:
        if content is None or yes:
            typer.echo("Error: give the fact; --yes applies only with --from.", err=True)
            raise typer.Exit(2)
        data = _write_note(content, "organization", _source(session, client), as_json)
        if not as_json:
            typer.echo(f"Suggested for everyone as note {_plain(data['id'])}. A reviewer decides whether everyone gets it.")
        return
    if session or client:
        typer.echo("Error: --session and --client do not apply with --from.", err=True)
        raise typer.Exit(2)
    statement = content if content is not None else _drafted(from_note, yes, as_json)
    resp = api_patch(f"{_NOTES_PATH}/{from_note}", json={"action": "promote", "content": statement})
    if resp.status_code != 200:
        _fail_note(resp, "suggest it for everyone")
    if as_json:
        typer.echo(_json.dumps(resp.json(), indent=2))
        return
    typer.echo("Suggested for everyone. A reviewer decides; your note stays as it is.")


def _drafted(note_id: str, yes: bool, as_json: bool) -> str:
    if as_json and not yes:
        typer.echo("Error: with --json, pass the statement or --yes.", err=True)
        raise typer.Exit(2)
    resp = api_post(f"{_NOTES_PATH}/{note_id}/promotion-draft")
    if resp.status_code != 200:
        _fail_note(resp, "draft a statement for everyone")
    statement = str(resp.json().get("statement") or "")
    if not statement:
        typer.echo("Agnes could not draft a statement for everyone; pass one as the argument.", err=True)
        raise typer.Exit(1)
    if yes:
        return statement
    typer.echo(f"Drafted for everyone: {_plain(statement)}")
    if not typer.confirm("Suggest this for everyone?", default=False):
        raise typer.Exit(1)
    return statement
```

`agnes memory settings`:

```python
_SETTINGS_PATH = "/api/me/memory/settings"

_CAPTURE_TEXT = {
    "off": "Agnes does not look for notes in your finished conversations on this instance.",
    "held": "Notes Agnes finds in your finished conversations wait for you, whatever you choose.",
    "gated": "With auto, a note about you in your own words from a finished conversation is saved at once; anything else waits.",
}


@memory_app.command("settings")
def memory_settings(
    mode: str | None = typer.Option(
        None,
        "--mode",
        click_type=click.Choice(["off", "propose", "auto"]),
        help="off; propose (Agnes asks first); auto (what you tell Agnes is saved at once)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change what Agnes may remember about you. Server-only: the setting lives on the server."""
    resp = api_put(_SETTINGS_PATH, json={"mode": mode}) if mode else api_get(_SETTINGS_PATH)
    if resp.status_code != 200:
        _fail_note(resp, "change the setting" if mode else "read the setting")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    if not data.get("personal_available"):
        typer.echo("Personal memory is not available to you on this instance.")
    else:
        typer.echo(f"Remember things about me: {data['mode']}")
        typer.echo(_CAPTURE_TEXT[data["automatic_capture"]])
    typer.echo("source: server")
```

`notes add` and `notes remove` (`:172-196`, `:214-220`) do not change. `remove` keeps sending `DELETE` without `erase`, so a person's undo line keeps meaning "take it out of use" on every server version.

In `command-ux.md`, add two rows to the *Server-only reads* table:

```markdown
| `agnes memory notes list` | a person's notes are server app-state; the file `agnes pull` may write for the agent is a rendering, not a copy to query; output ends with `source: server`. |
| `agnes memory settings` | the person's memory setting is server app-state; output ends with `source: server`. |
```

- [ ] **Step 4: Run the file and the CLI guards**

Run: `.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py tests/test_documentation_api_triple_surface.py -q` and `python3 scripts/verify_syncmap.py`
Expected: PASS, and no new-boolean-scope-flag warning.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/memory_user.py cli/query_hints.py .claude/skills/agnes-conventions/references/command-ux.md tests/db_pg/test_me_memory_notes_pg.py
git commit -m "feat(cli): agnes memory notes show|edit|approve|restore|delete, suggest --from and agnes memory settings"
```

### Task 6: One page, one address

**Files:**
- Create: `app/memory_page.py`
- Modify: `app/web/spa.py`:
  - the helpers at `:97-106`;
  - `GUARDS` at `:136-150`;
  - `ACCESS` at `:155-160`.
- Modify: `web/pages/me.memories.json` (title, guard, access, gate note); `web/pages/memory.items.json` (redirect only)
- Modify: `app/web/router.py`:
  - `memory_items_redirect`, after `notifications_redirect` at `:2046-2050`;
  - `_chat_user_memory_nav_enabled` at `:536-539`.
- Modify: `app/web/templates/library.html:2249` (the link)
- Modify: `app/documentation.py`:
  - `FEATURE_GATES` at `:168-184`;
  - `GATED_PATHS` at `:289-299`.
- Delete: `web/src/routes/memory/items.tsx`, `web/src/routes/memory/items.test.tsx` (its use case moves to Task 7's test)
- Test: `tests/test_memory_page_routes.py` (new; one test)

**Interfaces:**
- Consumes: `app.chat.user_memory.chat_user_memory_available()`, `user_memory_page_visible(user, *, resync)`, and `src.corporate_memory.delivery.delivery_enabled()`.
- Produces:
  - `memory_page_available() -> bool` and `memory_page_visible(user: dict | None, *, resync: bool = True) -> bool`, in `app/memory_page.py`;
  - the SPA guard and access key `memory_page`, and the docs gate `memory_page`;
  - `GET /memory/items` → `308 /me/memories?view=organisation[&q=…][&domain=…]`.

- [ ] **Step 1: Write the failing test** (basic coverage of the merged page's guard, the spec decision that either half opens it, and the redirect; exception 2: an address built from the caller's query forwards nothing but the search and the filter)

`tests/test_memory_page_routes.py`:

```python
from __future__ import annotations


def test_the_page_opens_with_either_half_and_the_old_address_keeps_only_search_and_filter(seeded_app, monkeypatch):
    import app.chat.user_memory as user_memory
    import src.corporate_memory.delivery as delivery

    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: False)
    monkeypatch.setattr(delivery, "delivery_enabled", lambda: False)
    assert client.get("/me/memories", headers=headers, follow_redirects=False).status_code == 302

    monkeypatch.setattr(delivery, "delivery_enabled", lambda: True)
    assert client.get("/me/memories", headers=headers, follow_redirects=False).status_code == 200

    old = client.get(
        "/memory/items?view=dismissed&q=churn&domain=d1&domain=d2&next=https://example.com/x",
        headers=headers,
        follow_redirects=False,
    )
    assert old.status_code == 308
    assert old.headers["location"] == "/me/memories?view=organisation&q=churn&domain=d1&domain=d2"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_memory_page_routes.py -q`
Expected: FAIL. The page is 302 with only corporate memory on (its guard is `chat_user_memory`), and `/memory/items` renders instead of redirecting.

- [ ] **Step 3: Implement**

`app/memory_page.py`:

```python
from __future__ import annotations

from typing import Any


def memory_page_available() -> bool:
    from app.chat.user_memory import chat_user_memory_available
    from src.corporate_memory.delivery import delivery_enabled

    return chat_user_memory_available() or delivery_enabled()


def memory_page_visible(user: dict[str, Any] | None, *, resync: bool = True) -> bool:
    from app.chat.user_memory import user_memory_page_visible
    from src.corporate_memory.delivery import delivery_enabled

    if not user:
        return False
    return user_memory_page_visible(user, resync=resync) or delivery_enabled()
```

`app/web/spa.py`: replace `_user_memory_page_visible` and `_chat_user_memory_available` (`:97-106`) with:

```python
def _memory_page_available() -> bool:
    from app.memory_page import memory_page_available

    return memory_page_available()


def _memory_page_visible(user: dict[str, Any]) -> bool:
    from app.memory_page import memory_page_visible

    return memory_page_visible(user)
```

In `GUARDS`, `"chat_user_memory": _chat_user_memory_available` becomes `"memory_page": _memory_page_available`. In `ACCESS`, `"user_memory": _user_memory_page_visible` becomes `"memory_page": _memory_page_visible`. Then check that nothing else names the old keys: `git grep -n '"chat_user_memory"\|"user_memory"' -- web/pages tests/test_spa*`. The other `chat_user_memory` hits are the switch and the docs gate, which stay.

`web/pages/me.memories.json`:

```json
{
  "path": "/me/memories",
  "status": {
    "state": "flipped"
  },
  "route": {
    "spa": true,
    "legacy": false,
    "title": "What Agnes remembers",
    "chrome": "app",
    "guard": "memory_page",
    "access": "memory_page",
    "admin": false,
    "private": true
  },
  "gate": {
    "maxDiffRatio": 0.001,
    "masks": [],
    "skip": "Postgres-only page: its guard (app/memory_page.py::memory_page_available) needs personal memory (chat_user_memory) or corporate memory, both Postgres-only, so on this DuckDB-backed gate server it redirects home. Covered by web/src/routes/me/memories.test.tsx."
  }
}
```

`web/pages/memory.items.json`:

```json
{
  "path": "/memory/items",
  "gate": {
    "maxDiffRatio": 0.001,
    "masks": [],
    "skip": "Never renders a page: `/memory/items` is a 308 to `/me/memories?view=organisation` (app/web/router.py::memory_items_redirect), kept for links made before the two memory pages merged; its target is gated under its own path.",
    "redirectOnly": true
  }
}
```

`app/web/router.py`, after `notifications_redirect`:

```python
@router.get("/memory/items", response_class=HTMLResponse)
async def memory_items_redirect(request: Request, user: dict = Depends(get_current_user)):
    """The old address of the items you receive → the *From your organisation* view of What Agnes remembers, keeping only its search and domain filter."""
    kept = [(key, value) for key, value in request.query_params.multi_items() if key in ("q", "domain")]
    return RedirectResponse(url="/me/memories?" + urlencode([("view", "organisation"), *kept]), status_code=308)
```

`urlencode` is already imported (`:15`). `src/audit_posture.py:2216` (`"GET /memory/items": "exempt:ui_support"`) stays as it is: the path is the same, now a redirect.

`_chat_user_memory_nav_enabled` (`:536-539`) becomes:

```python
def _chat_user_memory_nav_enabled(user: dict | None) -> bool:
    from app.memory_page import memory_page_visible

    return memory_page_visible(user, resync=False)
```

The account-menu and rail entry **What Agnes remembers** (`_app_rail.html:1030`, `:1124`) then shows whenever either half is on.

`app/web/templates/library.html:2249`: the href becomes `/me/memories?view=organisation`. The page is Jinja with no React head, so it stays Jinja (CLAUDE.md, *Pages still on Jinja*).

`app/documentation.py`: add `"memory_page": _gate_memory_page` to `FEATURE_GATES`, with

```python
def _gate_memory_page() -> bool:
    from app.memory_page import memory_page_available

    return memory_page_available()
```

beside `_gate_corporate_memory_v2`. In `GATED_PATHS`, replace `"/memory/items": "corporate_memory_v2"` with `"/me/memories": "memory_page"`.

Delete `web/src/routes/memory/items.tsx` and `web/src/routes/memory/items.test.tsx`, and the now empty `web/src/routes/memory/` directory if nothing else is in it.

- [ ] **Step 4: Run the test and the page guards**

Run: `.venv/bin/pytest tests/test_memory_page_routes.py tests/test_spa_shell.py tests/test_page_registry.py tests/test_web_pages_manifest.py tests/test_user_docs.py tests/test_web_guide_skill_sync.py tests/test_web_nav_user_parity.py -q`
Expected: PASS. `test_redirect_only_paths…` now reads `/memory/items` as a redirect from its handler, which is what `memory.items.json` declares.

- [ ] **Step 5: Commit**

```bash
git add app/memory_page.py app/web/spa.py app/web/router.py app/web/templates/library.html app/documentation.py web/pages/me.memories.json web/pages/memory.items.json tests/test_memory_page_routes.py
git rm -r web/src/routes/memory
git commit -m "feat(memory): What Agnes remembers opens with either half; /memory/items redirects to it"
```

### Task 7: The page

**Files:**
- Modify: `web/src/features/user-memory/api.ts` (as M13 Task 8 left it: re-pointed to the person routes; owned agents and their waiting notes through the façade)
- Modify: `web/src/features/user-memory/MemoryControls.tsx` (three choices)
- Modify: `web/src/features/user-memory/format.ts` (`budgetLine` takes the budget)
- Create: `web/src/features/user-memory/actions.tsx` (`noteRowActions`, `lessonRowActions`)
- Create: `web/src/features/user-memory/views.ts` (view ids, labels, search validation)
- Modify: `web/src/features/received-memory/columns.tsx` (drop `RECEIVED_VIEWS`; keep `ReceivedView` and `inView`)
- Modify: `web/src/routes/me/memories.tsx` (as M13 Task 8 left it)
- Test: `web/src/routes/me/memories.test.tsx` (re-pointed; copy-pinning tests deleted; the received-items test moved in; two new tests)

M13's `PromoteNoteDialog.tsx` and `columns.tsx` (its marks and the organisation line) are used unchanged.

**Interfaces:**
- Consumes:
  - Tasks 2 and 3's routes through `components['schemas']` (`NoteRow`, `NoteListResponse`, `NoteActionRequest`, `MemorySettingsOut`, `MemorySettingsIn`, and M13's `PromotionDraftOut` and `MemoryRow`);
  - from M13 Task 8: `PromoteNoteDialog` (`note, draft, drafting, busy, onCancel, onSubmit`), and `noteColumns` with its marks and organisation line;
  - `receivedMemoryApi`, `ReportDialog`, `RECEIVED_COLUMNS`, `receivedRowActions`, `itemSearchText` and `inView`;
  - the façade routes `GET /api/v1/agents`, `GET /api/v1/agents/{agent_id}/memories?status=pending` and `PATCH /api/v1/agents/{agent_id}/memories/{memory_id}`;
  - from the patterns barrel: `IndexPage`, `IndexSection`, `ViewTabs`, `RowActions`, `ConfirmAction`, `Note` and `StateView`;
  - `RadioGroup` from `@keboola/design`, as `web/src/features/wallet/settings/NotificationSettings.tsx:76` uses it.
- Produces:
  - `type MemoryView = 'about' | 'organisation' | 'agents'`, `MEMORY_VIEWS`, `SUBTITLES`, `viewHref(view)` and `validateMemorySearch(raw)`;
  - `noteRowActions(row, handlers): RowAction[]` and `lessonRowActions(row, busy, act): RowAction[]`;
  - `MemoryControls` with props `mode`, `capture`, `savingSetting`, `onModeChange`, `adding` and `onAdd`.

- [ ] **Step 1: Re-point the route test, and write the two new tests** (updates: each test's use case holds and only its requests moved; new: basic coverage of the three-way setting and of *Your agents*)

In `web/src/routes/me/memories.test.tsx`:
- **The fetch stub.** It records `url.search` beside `path`.
- **`mount`.** It takes `{ rows, mode, capture, agents, lessons, received, initial, overrides }` and registers these handlers:
  - `GET /api/me/memory/settings`, returning `{ mode, personal_available: true, organisation_available: true, agent_lessons_available: true, automatic_capture: capture ?? 'held', budget_chars: 24000 }`;
  - `PUT /api/me/memory/settings`;
  - `GET /api/me/memory/notes`, returning `{ data: rows, has_more: false, next_cursor: null, can_suggest: true }`, and `POST /api/me/memory/notes`;
  - `PATCH /api/me/memory/notes/<id>` and `DELETE /api/me/memory/notes/<id>` for each row;
  - `POST /api/me/memory/notes/<id>/promotion-draft`;
  - `GET /api/memory/received`;
  - `GET /api/v1/agents`;
  - `GET /api/v1/agents/<id>/memories` and `PATCH /api/v1/agents/<id>/memories/<lesson>` for each lesson.

  It starts the router at `initial ?? PAGE`, with `routes: [{ path: PAGE, spa: true }]`.

Then go through the existing tests:
- **Keep, re-pointed:**
  - *renders the three groups from one list with their actions*: drop its two header assertions (`:146-151`), which pin copy;
  - *sends the row actions, and deletes only after the confirm*: the paths become `/api/me/memory/notes/<id>`, and the `DELETE` is asserted with search `?erase=true`;
  - *edits an active note in a dialog prefilled with its text*;
  - *adds a note and shows it under Active*;
  - *keeps a note typed while the previous one was being added*.
- **Delete, because they pin copy or a state that no longer exists:**
  - *says notes are kept without asking…*;
  - *counts only active notes in the footer*;
  - *says the Active group is empty…*;
  - *says nothing is remembered yet…*;
  - *shows the empty state when there is no default agent, and creates nothing*: personal memory no longer needs a default agent.
- **Replace three with the first new test below:** *switches the setting between propose and off*, *turns the setting on from off as propose* and *shows auto as on, and off then on sends off then propose*. The use case (the chosen setting reaches the server) holds; the control changed from a switch to three choices.
- **Move in from `items.test.tsx`:** *dismissing an item sends it to the Dismissed view*, mounted at `/me/memories?view=organisation`, asserting the `PUT /api/memory/received/<id>/dismissal` request and that the item is then found inside `group('Dismissed')`.

The two new tests:

```tsx
  it('sends the setting the person picks, all three ways', async () => {
    const user = userEvent.setup()
    mount({ rows: THREE })
    await user.click(await screen.findByRole('radio', { name: /automatically/ }))
    await user.click(screen.getByRole('radio', { name: 'Off' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'PUT').map((c) => c.body)).toEqual([
        { mode: 'auto' },
        { mode: 'off' },
      ]),
    )
  })

  it('saves a note an agent the person owns is waiting on, through that agent', async () => {
    const user = userEvent.setup()
    mount({
      rows: THREE,
      agents: [{ id: 'ag1', name: 'Pricing helper', slug: 'pricing', is_default: false, owner_user_id: '1' }],
      lessons: { ag1: [note('l1', 'pending', 'Quotes are in EUR.', { agent_id: 'ag1' })] },
      initial: '/me/memories?view=agents',
    })
    const lessons = await group('Pricing helper')
    await user.click(await lessons.findByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'PATCH').map((c) => [c.path, c.body])).toEqual([
        ['/api/v1/agents/ag1/memories/l1', { action: 'approve' }],
      ]),
    )
  })
```

- [ ] **Step 2: Run it to verify it fails**

Run: `pnpm --dir web test -- src/routes/me/memories.test.tsx`
Expected: FAIL. The page still calls `/api/v1/agents/a1/memories`, so the re-pointed handlers answer 500 (`unhandled`), and there is no radio group and no *Your agents* view.

- [ ] **Step 3: The feature modules**

`web/src/features/user-memory/api.ts` keeps M13's `PromotionDraft` type and the shape of `promotionDraft`, re-pointed:

```ts
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type MemoryRow = components['schemas']['NoteRow']
export type MemoryList = components['schemas']['NoteListResponse']
export type NoteAction = components['schemas']['NoteActionRequest']['action']
export type PromotionDraft = components['schemas']['PromotionDraftOut']
export type MemorySettings = components['schemas']['MemorySettingsOut']
export type WriteMode = components['schemas']['MemorySettingsIn']['mode']
export type CaptureState = MemorySettings['automatic_capture']
export type AgentNote = components['schemas']['MemoryRow']
export type LessonAction = 'approve' | 'archive'
export type AgentRow = {
  id: string
  name?: string
  slug?: string
  is_default?: boolean
  owner_user_id?: string
}

const note = (memory_id: string) => ({ params: { path: { memory_id } } })

export function userMemoryApi(api: ApiClient) {
  return {
    settings: (): Promise<MemorySettings> => unwrap(api.GET('/api/me/memory/settings')),
    setMode: (mode: WriteMode): Promise<MemorySettings> =>
      unwrap(api.PUT('/api/me/memory/settings', { body: { mode } })),
    list: (): Promise<MemoryList> => unwrap(api.GET('/api/me/memory/notes')),
    add: (content: string) => unwrap(api.POST('/api/me/memory/notes', { body: { content } })),
    act: (id: string, action: NoteAction, content?: string): Promise<MemoryRow> =>
      unwrap(
        api.PATCH('/api/me/memory/notes/{memory_id}', {
          ...note(id),
          body: content === undefined ? { action } : { action, content },
        }),
      ),
    erase: (id: string) =>
      unwrap(
        api.DELETE('/api/me/memory/notes/{memory_id}', {
          params: { path: { memory_id: id }, query: { erase: true } },
        }),
      ),
    promotionDraft: (id: string): Promise<PromotionDraft> =>
      unwrap(api.POST('/api/me/memory/notes/{memory_id}/promotion-draft', note(id))),
    ownedAgents: async (userId: string): Promise<AgentRow[]> => {
      const body = (await unwrap(api.GET('/api/v1/agents'))) as { data?: AgentRow[] } | AgentRow[] | null
      const rows = Array.isArray(body) ? body : (body?.data ?? [])
      return rows.filter((a) => a.owner_user_id === userId && a.is_default !== true)
    },
    agentLessons: async (agentId: string): Promise<AgentNote[]> =>
      (
        await unwrap(
          api.GET('/api/v1/agents/{agent_id}/memories', {
            params: { path: { agent_id: agentId }, query: { status: 'pending', shared: true } },
          }),
        )
      ).data,
    actOnLesson: (agentId: string, memoryId: string, action: LessonAction) =>
      unwrap(
        api.PATCH('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
          body: { action },
        }),
      ),
  }
}
```

`defaultAgent` goes: the page no longer needs the person's default agent. The promotion is `act(id, 'promote', statement)`, as M13's page already calls it.

`web/src/features/user-memory/views.ts`:

```ts
export type MemoryView = 'about' | 'organisation' | 'agents'
export type MemorySearch = { view?: Exclude<MemoryView, 'about'>; q?: string; domain?: string[] }

export const MEMORY_VIEWS: { id: MemoryView; label: string }[] = [
  { id: 'about', label: 'About you' },
  { id: 'organisation', label: 'From your organisation' },
  { id: 'agents', label: 'Your agents' },
]

export const SUBTITLES: Record<MemoryView, string> = {
  about: 'Notes are used at the start of every conversation. Only you can see them.',
  organisation: 'The facts about your organisation that Agnes uses when it answers you.',
  agents: 'Notes your agents are waiting on you for. Once saved, they reach everyone who runs the agent.',
}

export function viewHref(view: MemoryView): string {
  return view === 'about' ? '/me/memories' : `/me/memories?view=${view}`
}

export function validateMemorySearch(raw: Record<string, unknown>): MemorySearch {
  const view = raw.view === 'organisation' || raw.view === 'agents' ? raw.view : undefined
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  const domain = Array.isArray(raw.domain)
    ? raw.domain.filter((value): value is string => typeof value === 'string')
    : typeof raw.domain === 'string'
      ? [raw.domain]
      : []
  return { ...(view && { view }), ...(q && { q }), ...(domain.length > 0 && { domain }) }
}
```

`web/src/features/user-memory/actions.tsx` moves M13's `actionsFor` out of the route and adds **Edit and save**:

```tsx
import type { RowAction } from '../../patterns'
import type { AgentNote, LessonAction, MemoryRow, NoteAction } from './api'

export interface NoteHandlers {
  busy: boolean
  canSuggest: boolean
  act: (row: MemoryRow, action: NoteAction) => void
  edit: (row: MemoryRow, action: 'edit' | 'approve') => void
  erase: (row: MemoryRow) => void
  promote: (row: MemoryRow) => void
}

export function noteRowActions(row: MemoryRow, h: NoteHandlers): RowAction[] {
  const run = (action: NoteAction) => () => h.act(row, action)
  if (row.status === 'pending')
    return [
      { label: 'Save', tone: 'primary', disabled: h.busy, onClick: run('approve') },
      { label: 'Edit and save', disabled: h.busy, onClick: () => h.edit(row, 'approve') },
      { label: 'Dismiss', disabled: h.busy, onClick: run('archive') },
    ]
  if (row.status === 'active')
    return [
      { label: 'Edit', disabled: h.busy, onClick: () => h.edit(row, 'edit') },
      ...(h.canSuggest
        ? [
            {
              label: row.promotion?.status === 'submitted' ? 'Under review' : 'Suggest for everyone',
              disabled: h.busy,
              onClick: () => h.promote(row),
            },
          ]
        : []),
      { label: 'Remove', disabled: h.busy, onClick: run('archive') },
    ]
  return [
    { label: 'Restore', disabled: h.busy, onClick: run('restore') },
    { label: 'Delete for good', tone: 'danger', disabled: h.busy, onClick: () => h.erase(row) },
  ]
}

export function lessonRowActions(
  row: AgentNote,
  busy: boolean,
  act: (row: AgentNote, action: LessonAction) => void,
): RowAction[] {
  return [
    { label: 'Save', tone: 'primary', disabled: busy, onClick: () => act(row, 'approve') },
    { label: 'Dismiss', disabled: busy, onClick: () => act(row, 'archive') },
  ]
}
```

The suggest action matches M13 Task 8 Step 4: **Under review** opens the dialog's waiting state.

*Your agents* renders its notes with `noteColumns` too. U18 is met at the source: M9a writes the owner as `written_by_user_id`, no `source_session_id`, and only the conversation's date in `reason` (spec decision of 2026-10-14). So the row has nothing that names the caller, and the **From a conversation** link never renders. Widen `noteColumns`' and `noteDate`'s row type to `MemoryRow | AgentNote`, and in `format.ts`, `budgetLine(active, budgetChars)` replaces the literal `24 000` with `budgetChars.toLocaleString('en')`, so the figure is the server's (`budget_chars`) and follows M12's allocator when it lands.

`web/src/features/user-memory/MemoryControls.tsx`: the `Switch` becomes a `RadioGroup<WriteMode>`, and the add-a-note field stays as it is (`:59-80`):

```tsx
import { Button, Label, RadioGroup, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import type { CaptureState, WriteMode } from './api'

const FROM_FINISHED = ' Agnes also proposes notes from the chats you type; each one waits for you here.'

function choices(capture: CaptureState): { value: WriteMode; label: string; description: string }[] {
  return [
    { value: 'off', label: 'Off', description: "Agnes doesn't use the notes below and doesn't propose new ones." },
    {
      value: 'propose',
      label: 'On',
      description:
        'Agnes may propose notes during a conversation. Nothing is kept until you save it.' +
        (capture === 'off' ? '' : FROM_FINISHED),
    },
    {
      value: 'auto',
      label: 'Save what I tell Agnes automatically',
      description:
        'What you tell Agnes about yourself in a conversation is saved right away; you can edit or remove it below.' +
        (capture === 'held'
          ? ' Notes Agnes finds in your finished conversations still wait for you here.'
          : capture === 'gated'
            ? ' Notes Agnes finds in your finished conversations are saved too when they are about you, in your own words; your next chat lists them with an undo. Anything else waits for you here.'
            : ''),
    },
  ]
}

export interface MemoryControlsProps {
  mode: WriteMode
  capture: CaptureState
  savingSetting: boolean
  onModeChange: (mode: WriteMode) => void
  adding: boolean
  onAdd: (content: string) => Promise<unknown>
}

export function MemoryControls({ mode, capture, savingSetting, onModeChange, adding, onAdd }: MemoryControlsProps) {
  const settingId = useId()
  const noteId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()

  const submit = () => {
    if (text === '' || adding) return
    const submitted = text
    onAdd(submitted).then(
      () => setDraft((current) => (current.trim() === submitted ? '' : current)),
      () => undefined,
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4 tw:mb-6">
      <div className="tw:flex tw:flex-col tw:gap-2">
        <Label id={settingId}>Remember things about me</Label>
        <RadioGroup<WriteMode>
          aria-labelledby={settingId}
          value={mode}
          disabled={savingSetting}
          onValueChange={onModeChange}
        >
          {choices(capture).map((choice) => (
            <RadioGroup.Item key={choice.value} value={choice.value} description={choice.description}>
              {choice.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
      </div>
      {/* the add-a-note block, unchanged from :59-80 */}
    </div>
  )
}
```

The JSX placeholder above stands for today's lines `:59-80`, moved as they are. Write them out; do not keep the placeholder (no comments in code). `StartConversationLink` goes: the empty state it served (no default agent) no longer exists. Remove its import wherever it is used.

How the copy stays true under the hold:
- **`auto` is not a promise about automatic capture.** It means what `write_memory` does today: a `remember` note is active on write (spec §6).
- **Only `gated` says that captured notes are saved,** and that state exists only once `AUTO_APPLY_HELD` is `False`.

`web/src/features/received-memory/columns.tsx`: delete `RECEIVED_VIEWS`. It only fed the deleted route's view tabs, and `pnpm lint` flags it as unused.

- [ ] **Step 4: The route**

`web/src/routes/me/memories.tsx`, whole file. M13's promotion pieces are carried over as they are: the `draft` query, the promote branch of `act`'s `onSuccess`, the draft-error toast, and `PromoteNoteDialog` with its props. They are re-pointed to the person routes.

```tsx
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  IndexPage,
  IndexSection,
  Note,
  RowActions,
  StateView,
  ViewTabs,
  type FacetSelection,
} from '../../patterns'
import { receivedMemoryApi, type ReceivedItem } from '../../features/received-memory/api'
import {
  inView,
  itemSearchText,
  RECEIVED_COLUMNS,
  receivedRowActions,
} from '../../features/received-memory/columns'
import { ReportDialog } from '../../features/received-memory/ReportDialog'
import { lessonRowActions, noteRowActions } from '../../features/user-memory/actions'
import {
  userMemoryApi,
  type AgentNote,
  type LessonAction,
  type MemorySettings,
  type MemoryRow,
  type NoteAction,
  type WriteMode,
} from '../../features/user-memory/api'
import { BudgetLine, noteColumns } from '../../features/user-memory/columns'
import { EditNoteDialog } from '../../features/user-memory/EditNoteDialog'
import { budgetLine, failureText } from '../../features/user-memory/format'
import { MemoryControls } from '../../features/user-memory/MemoryControls'
import { PromoteNoteDialog } from '../../features/user-memory/PromoteNoteDialog'
import {
  MEMORY_VIEWS,
  SUBTITLES,
  validateMemorySearch,
  viewHref,
  type MemoryView,
} from '../../features/user-memory/views'

const KEY = ['user-memory'] as const
const RECEIVED_KEY = ['memory', 'received'] as const
const EMPTY_TEXT =
  'Nothing remembered yet. Notes Agnes suggests in your conversations, and notes you add, appear here.'

export const Route = createFileRoute('/me/memories')({
  validateSearch: validateMemorySearch,
  component: WhatAgnesRemembersRoute,
})

type Editing = { row: MemoryRow; action: 'edit' | 'approve' }

function WhatAgnesRemembersRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => userMemoryApi(api), [api])
  const receivedClient = useMemo(() => receivedMemoryApi(api), [api])
  const queryClient = useQueryClient()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const userId = bootstrap.user.id ?? ''
  const [editing, setEditing] = useState<Editing | null>(null)
  const [deleting, setDeleting] = useState<MemoryRow | null>(null)
  const [promoting, setPromoting] = useState<MemoryRow | null>(null)
  const [reporting, setReporting] = useState<ReceivedItem | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const [term, setTerm] = useState(search.q ?? '')

  useEffect(() => {
    setTerm(search.q ?? '')
  }, [search.q])

  useEffect(() => {
    if (term === (search.q ?? '')) return
    const timer = window.setTimeout(() => {
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, q: term.trim() === '' ? undefined : term.trim() }),
        replace: true,
      })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [term, search.q, navigate])

  const settings = useQuery({ queryKey: [...KEY, 'settings'], queryFn: () => client.settings() })
  const personal = settings.data?.personal_available === true
  const organisation = settings.data?.organisation_available === true
  const notes = useQuery({ queryKey: [...KEY, 'notes'], queryFn: () => client.list(), enabled: personal })
  const items = useQuery({ queryKey: RECEIVED_KEY, queryFn: () => receivedClient.list(), enabled: organisation })
  const agents = useQuery({
    queryKey: [...KEY, 'agents', userId],
    queryFn: () => client.ownedAgents(userId),
    enabled: settings.data?.agent_lessons_available === true,
  })
  const lessonQueries = useQueries({
    queries: (agents.data ?? []).map((agent) => ({
      queryKey: [...KEY, 'lessons', agent.id],
      queryFn: () => client.agentLessons(agent.id),
    })),
  })
  const waiting = (agents.data ?? [])
    .map((agent, index) => ({ agent, lessons: lessonQueries[index] }))
    .filter((entry) => (entry.lessons?.data?.length ?? 0) > 0)
  const draft = useQuery({
    queryKey: [...KEY, 'draft', promoting?.id ?? ''],
    queryFn: () => client.promotionDraft(promoting?.id ?? ''),
    enabled: promoting !== null && promoting.promotion?.status !== 'submitted',
    staleTime: Infinity,
    retry: false,
  })

  const fail = (e: Error) => toast(failureText(e), 'error')
  const refreshNotes = () => queryClient.invalidateQueries({ queryKey: [...KEY, 'notes'] })

  useEffect(() => {
    if (draft.error) fail(draft.error)
  }, [draft.error])

  const act = useMutation({
    mutationFn: ({ id, action, content }: { id: string; action: NoteAction; content?: string }) =>
      client.act(id, action, content),
    onSuccess: (_row, vars) => {
      setEditing(null)
      if (vars.action === 'promote') {
        setPromoting(null)
        toast('Suggested for everyone. A reviewer decides whether everyone gets it.', 'success')
      }
      return refreshNotes()
    },
    onError: fail,
  })
  const add = useMutation({ mutationFn: (content: string) => client.add(content), onSuccess: refreshNotes, onError: fail })
  const erase = useMutation({
    mutationFn: (id: string) => client.erase(id),
    onSuccess: () => {
      setDeleting(null)
      return refreshNotes()
    },
    onError: fail,
  })
  const setMode = useMutation({
    mutationFn: (mode: WriteMode) => client.setMode(mode),
    onSuccess: (next) => queryClient.setQueryData<MemorySettings>([...KEY, 'settings'], next),
    onError: fail,
  })
  const lesson = useMutation({
    mutationFn: ({ agentId, id, action }: { agentId: string; id: string; action: LessonAction }) =>
      client.actOnLesson(agentId, id, action),
    onSuccess: (_row, vars) => queryClient.invalidateQueries({ queryKey: [...KEY, 'lessons', vars.agentId] }),
    onError: fail,
  })
  const toggle = useMutation({
    onMutate: (item: ReceivedItem) => setWriting((current) => [...current, item.id]),
    onSettled: (_result, _error, item: ReceivedItem) =>
      setWriting((current) => current.filter((id) => id !== item.id)),
    mutationFn: (item: ReceivedItem) =>
      item.dismissed ? receivedClient.restore(item.id) : receivedClient.dismiss(item.id),
    onSuccess: (_result, item: ReceivedItem) => {
      toast(item.dismissed ? 'Restored. Agnes uses it for you again.' : 'Dismissed for you.', 'success')
      return queryClient.invalidateQueries({ queryKey: RECEIVED_KEY })
    },
    onError: (e: Error) => toast('That did not work: ' + e.message, 'error'),
  })
  const report = useMutation({
    mutationFn: ({ item, note }: { item: ReceivedItem; note: string }) => receivedClient.report(item.id, note),
    onSuccess: () => {
      setReporting(null)
      toast('Thanks — a reviewer will look at it.', 'success')
    },
    onError: (e: Error) => toast('The report was not sent: ' + e.message, 'error'),
  })

  const available: Record<MemoryView, boolean> = { about: personal, organisation, agents: waiting.length > 0 }
  const shown = MEMORY_VIEWS.filter((v) => available[v.id])
  const view: MemoryView = shown.find((v) => v.id === (search.view ?? 'about'))?.id ?? shown[0]?.id ?? 'about'

  const all = notes.data?.data ?? []
  const pending = all.filter((r) => r.status === 'pending')
  const active = all.filter((r) => r.status === 'active')
  const archived = all.filter((r) => r.status === 'archived')
  const used = items.data?.filter((item) => inView(item, 'used'))
  const dismissed = items.data?.filter((item) => inView(item, 'dismissed'))
  const counts: Record<MemoryView, number | undefined> = {
    about: notes.data ? active.length : undefined,
    organisation: used?.length,
    agents: waiting.reduce((sum, entry) => sum + (entry.lessons.data?.length ?? 0), 0),
  }

  const noteHandlers = {
    busy: act.isPending || erase.isPending,
    canSuggest: notes.data?.can_suggest === true,
    act: (row: MemoryRow, action: NoteAction) => act.mutate({ id: row.id, action }),
    edit: (row: MemoryRow, action: 'edit' | 'approve') => setEditing({ row, action }),
    erase: setDeleting,
    promote: setPromoting,
  }
  const noteSlice = (rows: MemoryRow[]) => ({
    data: notes.data === undefined ? undefined : rows,
    isPending: notes.isPending,
    isError: notes.isError,
    error: notes.error,
  })
  const noteBody = (empty: string) => ({
    columns: noteColumns(all),
    rowKey: (r: MemoryRow) => r.id,
    rowActions: (r: MemoryRow) => <RowActions actions={noteRowActions(r, noteHandlers)} />,
    messages: {
      loading: 'Loading notes…',
      failed: notes.error ? 'Failed to load notes: ' + failureText(notes.error) : undefined,
      empty,
    },
  })
  const itemSlice = (rows: ReceivedItem[] | undefined) => ({
    data: rows,
    isPending: items.isPending,
    isError: items.isError,
    error: items.error,
  })
  const itemBody = (empty: string) => ({
    columns: RECEIVED_COLUMNS,
    rowKey: (item: ReceivedItem) => item.id,
    rowActions: (item: ReceivedItem) =>
      receivedRowActions(
        item,
        { onDismiss: (row) => toggle.mutate(row), onRestore: (row) => toggle.mutate(row), onReport: setReporting },
        writing.includes(item.id),
      ),
    messages: {
      loading: 'Loading the memory items you receive…',
      empty,
      nothingFound: 'No memory item matches.',
      failed: items.error ? 'Failed to load: ' + items.error.message : undefined,
    },
  })
  const selection: FacetSelection = search.domain ? { domain: search.domain } : {}

  const sections = settings.isPending ? (
    <StateView state="loading" message="Loading…" />
  ) : settings.isError ? (
    <StateView state="failed" message={'Failed to load: ' + failureText(settings.error)} />
  ) : view === 'about' ? (
    <>
      {pending.length > 0 && (
        <IndexSection
          title="Waiting for you"
          meta={String(pending.length)}
          query={noteSlice(pending)}
          body={noteBody('Nothing is waiting for you.')}
        />
      )}
      <IndexSection
        title="Active"
        query={noteSlice(active)}
        body={{
          ...noteBody(all.length === 0 ? EMPTY_TEXT : 'No active notes.'),
          footer:
            active.length > 0 ? (
              <BudgetLine text={budgetLine(active, settings.data?.budget_chars ?? 0)} />
            ) : undefined,
        }}
      />
      {archived.length > 0 && (
        <IndexSection title="Removed" query={noteSlice(archived)} body={noteBody('Nothing removed.')} />
      )}
    </>
  ) : view === 'organisation' ? (
    <>
      <IndexSection<ReceivedItem>
        title="Used for you"
        query={itemSlice(used)}
        search={{
          label: 'Search memory items',
          placeholder: 'Search by title or text',
          value: term,
          onChange: setTerm,
          searchText: itemSearchText,
        }}
        facets={{
          label: 'Filter memory items',
          list: [{ key: 'domain', label: 'Domain', values: (item: ReceivedItem) => item.domain_names }],
          selection,
          onChange: (next: FacetSelection) => {
            const domain = next.domain ?? []
            void navigate({
              resetScroll: false,
              search: (prev) => ({ ...prev, domain: domain.length > 0 ? [...domain] : undefined }),
            })
          },
        }}
        count={{ noun: 'memory item' }}
        body={itemBody('No memory items reach you yet.')}
      />
      {(dismissed?.length ?? 0) > 0 && (
        <IndexSection<ReceivedItem>
          title="Dismissed"
          query={itemSlice(dismissed)}
          body={itemBody('You have not dismissed any memory items.')}
        />
      )}
    </>
  ) : (
    <>
      {waiting.map(({ agent, lessons }) => (
        <IndexSection<AgentNote>
          key={agent.id}
          title={agent.name ?? agent.slug ?? agent.id}
          meta={String(lessons.data?.length ?? 0)}
          query={{ data: lessons.data, isPending: lessons.isPending, isError: lessons.isError, error: lessons.error }}
          body={{
            columns: noteColumns(lessons.data ?? []),
            rowKey: (row: AgentNote) => row.id,
            rowActions: (row: AgentNote) => (
              <RowActions
                actions={lessonRowActions(row, lesson.isPending, (target, action) =>
                  lesson.mutate({ agentId: agent.id, id: target.id, action }),
                )}
              />
            ),
            messages: { loading: 'Loading notes…', empty: 'Nothing is waiting for you.' },
          }}
        />
      ))}
    </>
  )

  return (
    <IndexPage
      header={{ eyebrow: 'Account', title: 'What Agnes remembers', subtitle: SUBTITLES[view] }}
      views={
        shown.length > 1 ? (
          <ViewTabs
            views={shown.map((v) => ({ id: v.id, label: v.label, href: viewHref(v.id), count: counts[v.id] }))}
            activeId={view}
            onSelect={(id) => {
              void navigate({
                resetScroll: false,
                search: (prev) => ({
                  ...prev,
                  view: id === 'organisation' || id === 'agents' ? id : undefined,
                }),
              })
            }}
          />
        ) : undefined
      }
      intro={
        view === 'about' && settings.data?.mode ? (
          <MemoryControls
            mode={settings.data.mode}
            capture={settings.data.automatic_capture}
            savingSetting={setMode.isPending}
            onModeChange={(mode) => setMode.mutate(mode)}
            adding={add.isPending}
            onAdd={(content) => add.mutateAsync(content)}
          />
        ) : undefined
      }
      notice={
        view === 'about' && active.some((r) => r.in_budget === false) ? (
          <Note tone="warn">Some notes are over the limit and are not loaded.</Note>
        ) : undefined
      }
      sections={sections}
    >
      {editing && (
        <EditNoteDialog
          initial={editing.row.content}
          busy={act.isPending}
          onCancel={() => setEditing(null)}
          onSave={(content) => act.mutate({ id: editing.row.id, action: editing.action, content })}
        />
      )}
      {deleting && (
        <ConfirmAction
          open
          title="Delete this note for good?"
          body="It is removed for good and cannot be restored."
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={erase.isPending}
          onCancel={() => setDeleting(null)}
          onConfirm={() => erase.mutate(deleting.id)}
        />
      )}
      {promoting && (
        <PromoteNoteDialog
          note={promoting}
          draft={draft.data}
          drafting={draft.isFetching}
          busy={act.isPending}
          onCancel={() => setPromoting(null)}
          onSubmit={(statement) => act.mutate({ id: promoting.id, action: 'promote', content: statement })}
        />
      )}
      <ReportDialog
        item={reporting}
        busy={report.isPending}
        onSubmit={(item, note) => report.mutate({ item, note })}
        onDismiss={() => setReporting(null)}
      />
    </IndexPage>
  )
}
```

Before you rely on this file, check three things:
- **`IndexSection` with `count`.** If its `count` needs `facets` to show anything, keep it. Otherwise drop it rather than add a second readout.
- **`receivedClient.list()`.** It must return dismissed items too (`include_dismissed=true`), as `/memory/items` relied on. Read `web/src/features/received-memory/api.ts:7-27`.
- **The `useQueries` result.** Each entry is the query for the same index of `agents.data`, as TanStack Query guarantees.

- [ ] **Step 5: Run the web checks**

Run: `pnpm --dir web check`
Expected: lint, format, typecheck, vitest and build all pass. Among them:
- `archetype-guard.test.ts` reads one `IndexPage` from the route;
- `list-toolbar-guard.test.ts` sees no use of the frozen `filter` slot;
- `design-system-baseline.test.ts` sees no native element.

`memories.test.tsx` passes with the edits from Step 1.

- [ ] **Step 6: Look at it**

Start the app with the `local-chat-ui` skill's recipe, on Postgres, with `chat_user_memory`, `corporate_memory_v2`, `session_analysis` and `personal_memory_capture` on. Open `/me/memories`, and check five things:
1. **About you.** The three choices show the `held` wording, and choosing one survives a reload.
2. **Removed notes.** A removed note offers **Delete for good**, and the confirm erases it.
3. **Suggest for everyone.** On a note in use, it opens M13's dialog, and submitting turns the action into **Under review**. Without a model key, the dialog shows its could-not-draft state.
4. **The old address.** `/memory/items?q=x` lands on *From your organisation* with the search filled.
5. **Your agents.** Create a named agent you own and insert a pending note at `agent:<its id>` with `memory_notes_repo().create(...)`. *Your agents* appears, and **Save** moves the note to active (check with `agnes agent memory list <slug>`).

Paste a screenshot of each view into the PR. Take it at the top of the page: scrolled screenshots in the Browser pane come out blank.

- [ ] **Step 7: Commit**

```bash
git add web/src/features/user-memory/ web/src/features/received-memory/columns.tsx web/src/routes/me/memories.tsx web/src/routes/me/memories.test.tsx
git commit -m "feat(web): What Agnes remembers with About you, From your organisation and Your agents"
```

### Task 8: The person page for admins, and the admin CLI

**Files:**
- Modify: `web/src/features/admin-user-detail/api.ts` (`memorySummary`, `eraseMemory`), `types.ts` (`MemorySummary`), `sections.tsx` (a `memory` section in `userSections`, `:694-747`)
- Modify: `web/src/routes/admin/users_.$user_id.tsx`:
  - the query;
  - the mutation;
  - the ⋯ menu (`:169-177`);
  - the confirm (`:261-311`).
- Check, and complete where M11 left it short: `cli/commands/admin.py` (`agnes admin user memory summary|erase`)

**Interfaces:**
- Consumes: M11's `GET /api/admin/users/{user_id}/memory/summary` → `{active, waiting, retired, last_write}` and `DELETE /api/admin/users/{user_id}/memory` → `204`, and the shared `FactList` and `ConfirmAction`.
- Produces:
  - `MemorySummary = { active: number; waiting: number; retired: number; last_write: string | null }`;
  - a section `{ id: 'memory', title: 'Personal memory' }`, present only when the summary loaded;
  - the menu item **Erase personal memory**.

No new test. M11's `tests/db_pg/test_admin_user_memory_pg.py` covers the routes, and this task only wires them into a page; it is verified by running it (Step 4).

- [ ] **Step 1: The API calls and the section**

`api.ts`:

```ts
    memorySummary: (user_id: string): Promise<MemorySummary> =>
      unwrap(api.GET('/api/admin/users/{user_id}/memory/summary', path(user_id))),
    eraseMemory: (user_id: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/admin/users/{user_id}/memory', path(user_id))),
```

`sections.tsx`: `SectionInputs` gains `memory?: MemorySummary`, and `userSections` appends:

```tsx
    ...(inputs.memory
      ? [
          {
            id: 'memory',
            title: 'Personal memory',
            collapsible: 'closed' as const,
            body: (
              <FactList
                facts={[
                  { label: 'In use', value: String(inputs.memory.active) },
                  { label: 'Waiting', value: String(inputs.memory.waiting) },
                  { label: 'Removed', value: String(inputs.memory.retired) },
                  { label: 'Last saved', value: inputs.memory.last_write ?? 'Never' },
                ]}
              />
            ),
          },
        ]
      : []),
```

Counts only, never a note's text (spec §7.3). Import `FactList` from the patterns barrel.

- [ ] **Step 2: The route**

In `users_.$user_id.tsx`:

```tsx
  const memory = useQuery({
    queryKey: [...key, 'memory'],
    queryFn: () => client.memorySummary(user_id),
    retry: false,
  })

  const eraseMemory = useMutation({
    mutationFn: () => client.eraseMemory(user_id),
    onSuccess: () => {
      toast('Personal memory erased', 'success')
      setConfirm(null)
      return queryClient.invalidateQueries({ queryKey: [...key, 'memory'] })
    },
    onError: failed,
  })
```

The changes, in order:
- **The confirm kind.** `Confirm` gains `| { kind: 'erase-memory' }`.
- **The menu.** `menuFor` appends `...(memory.data ? [{ label: 'Erase personal memory', danger: true, onSelect: () => setConfirm({ kind: 'erase-memory' }) }] : [])`.
- **The busy state.** `confirmBusy` includes `eraseMemory.isPending`.
- **The confirm's chains.** Each gains one branch:
  - title: `` `Erase ${name}'s personal memory?` ``;
  - body: `'Their own notes, the notes their runs wrote in agents, and what Agnes picked up for them are deleted for good. Notes an agent's owner shared stay with that agent. This cannot be undone.'`;
  - confirm label: `'Erase'`;
  - `onConfirm`: `else if (confirm?.kind === 'erase-memory') eraseMemory.mutate()`.
- **The section input.** `userSections` receives `memory: memory.data`.

A summary that answers 404 or 501 (personal memory off, or the DuckDB app-state backend) leaves `memory.data` undefined. The section and the menu item then do not appear.

The mirror rule: this page's Jinja twin, `/_legacy/admin/users/{user_id}`, got the same counts and button in M11 Task 7. If it did not, add them there in this task, and say which head carries what in the PR.

- [ ] **Step 3: The admin CLI**

Run: `.venv/bin/agnes admin user memory --help`
Expected: `summary` and `erase` are listed (M11 Task 7). Then check each against this list, and add only what is missing, in `cli/commands/admin.py`:
- the user argument takes an id or an email, through `_resolve_user_id` (`:1410`);
- `summary` takes `--json` and its text output ends with `source: server`;
- `erase` refuses without `--yes` in a non-interactive run, and otherwise asks with `typer.confirm`;
- `erase` prints the counts it erased.

If M11 merged without the group, build it as this list says, over the two routes. Then register it in the triple-surface `_EXEMPT` entries M11's plan names, with "an admin erase of a person's memory is never an agent tool".

- [ ] **Step 4: Run it**

Run: `pnpm --dir web check`; then, on the local instance of Task 7 Step 6, signed in as an admin:
- open `/admin/users/<a test user>`: the **Personal memory** section shows the counts;
- choose **Erase personal memory**: after the confirm, the counts are 0 and `agnes memory notes list` for that user is empty;
- run `agnes admin user memory summary <email>`, which agrees with the page.

Expected: all three hold. Paste the outputs into the PR.

- [ ] **Step 5: Commit**

```bash
git add web/src/features/admin-user-detail/ "web/src/routes/admin/users_.\$user_id.tsx" cli/commands/admin.py
git commit -m "feat(web): personal-memory counts and erase on an admin's person page"
```

### Task 9: User docs, guide, glossary, CHANGELOG, verification

**Files:**
- Modify: `app/user_docs/chat-memory.md`:
  - `## See and manage your notes` becomes `## What Agnes remembers` and `## Choose what Agnes may remember`, keeping M13's `## Suggest a note for everyone` section;
  - `## From Claude Code or Codex` lists the new commands;
  - M9's paragraph on automatic notes is replaced.
- Modify: `app/user_docs/corporate-memory.md:27,44,50` (the three links to `/memory/items`)
- Modify: `app/user_docs/agents.md` (`## Agent memory`: where an owner decides on waiting notes)
- Modify: `app/user_docs/cli-and-claude-code.md:107-108`
- Modify: `app/initial_workspace_default/.claude/skills/agnes-web-guide/references/user-pages.md:189` and the identical `src/_builtin_marketplace/plugins/agnes-analyst/skills/agnes-web-guide/references/user-pages.md:189`
- Modify: `GLOSSARY.md` (the **User Memory** entry, through `agnes-domain-language`)
- Create: `changelog.d/what-agnes-remembers.md`

- [ ] **Step 1: The user guide**

`chat-memory.md`, replacing `## See and manage your notes`:

```markdown
## What Agnes remembers

The page [What Agnes remembers](/me/memories) shows what {{ brand }} keeps for you. Open it from the account menu entry **What Agnes remembers**, from the **See all notes** link under a note you just saved, or at [/me/memories](/me/memories).

**About you** holds your own notes, in three groups:

- **Waiting for you** holds notes {{ brand }} proposed that you have not decided on yet. **Save** keeps one, **Edit and save** lets you change the wording first, and **Dismiss** drops it.
- **Active** holds the notes in use. **Edit** changes the wording, **Remove** takes a note out of use, and **Suggest for everyone** offers what the note taught you to your organization.
- **Removed** holds notes you took out of use. **Restore** brings one back. **Delete for good** erases it with its history, and cannot be undone.

To write a note yourself, type it into **Add a note** and press **Add**. A note you add or edit applies from your next conversation.

**From your organisation** lists the memory items {{ brand }} uses when it answers you; [Knowledge and memory](/documentation/corporate-memory) explains dismissing and reporting them.

**Your agents** appears only when an agent you own has notes waiting for you: what it learned in its conversations, and notes its runs proposed. **Save** keeps a note for everyone who runs the agent; **Dismiss** drops it. You see each note and the date of its conversation, never who had the conversation.

## Choose what Agnes may remember

The setting **Remember things about me**, at the top of **About you**, has three choices:

- **Off**: {{ brand }} does not use your notes and does not propose new ones. Your notes stay on the page until you turn it on again.
- **On**, the default: {{ brand }} may propose a note during a conversation, and nothing is kept until you save it.
- **Save what I tell Agnes automatically**: when you tell {{ brand }} something about yourself in a conversation, it is saved at once, and the line under the answer reads **Remembered** with **Remove**.

When your organization has turned it on, {{ brand }} also proposes notes from your finished conversations and the Claude Code sessions you upload. Each one of those waits under **Waiting for you**, whichever choice you made; the description under the third choice says so whenever that is the case on your instance.
```

M13's `## Suggest a note for everyone` section stays as M13 wrote it. If it names the page's old title or its address, update those to *What Agnes remembers* and [/me/memories](/me/memories).

Replace M9's paragraph that begins "If you chose to save notes automatically" with nothing: the setting's section above says what is true while the hold stands, and the page words the third choice from the server. Keep M9's other sentences (what capture leaves out, and that conversations shared with others are never used).

In `## From Claude Code or Codex`, keep the paragraph and the `remove` example, and replace the closing paragraph with:

```markdown
A fact for everyone goes through `agnes memory notes suggest "<the fact>"` instead and waits for a reviewer, exactly like **Suggest for everyone** in the chat; `agnes memory notes suggest --from <id>` offers what one of your notes in use taught you, from a statement {{ brand }} drafts for you to confirm. `agnes memory notes list` shows what is saved (add a word to search, or `--status pending` for what waits for you), and `approve`, `edit`, `restore` and `delete` do what the buttons on [What Agnes remembers](/me/memories) do. `agnes memory settings` shows the setting, and `agnes memory settings --mode off|propose|auto` changes it. A note saved from your computer applies from your next conversation on every surface, the web chat included. With **Remember things about me** off, saving is refused and the agent stops asking.
```

`corporate-memory.md`: each `[Items you receive](/memory/items)` becomes `[From your organisation](/me/memories?view=organisation) on What Agnes remembers`. Reword the sentence around it so it still reads.

`agents.md`, `## Agent memory`: add one paragraph saying that an owner sees the notes their agents are waiting on under **Your agents** on [What Agnes remembers](/me/memories?view=agents), and saves or dismisses them there. `agnes agent memory` still lists and curates every note, and `agnes agent memory promote` suggests one for everyone (M13).

`cli-and-claude-code.md:107-108`:

```markdown
| `agnes memory notes list [TERM]` | Shows what {{ brand }} remembers about you, or the notes that contain TERM |
| `agnes memory notes add "<note>"` | Saves a note about you that you confirmed; `remove <id>` takes it back, `approve`, `edit`, `restore` and `delete` do what the notes page does, `suggest` offers a fact to everyone and `suggest --from <id>` offers what a note taught you |
| `agnes memory settings` | Shows, or with `--mode`, changes what {{ brand }} may remember about you |
```

Both `user-pages.md` copies, line 189:

```markdown
- `/me/memories` — What Agnes remembers: under About you, see, add, save, edit, remove, restore and delete the notes Agnes keeps about them, suggest a note's lesson for everyone, and choose Off, On (ask first) or Save automatically; under From your organisation, the memory items they receive, which they can dismiss or report; and, for an agent's owner, the notes their agents are waiting on. `/memory/items` redirects here.
```

- [ ] **Step 2: The glossary**

Through `agnes-domain-language`, in **User Memory** as M12 left it, the sentence "a person can turn it off for themselves" becomes "a person chooses for themselves whether it is off, asks before it keeps anything, or keeps what they tell it at once". No new term: *What Agnes remembers* is a page name, and *About you* / *From your organisation* / *Your agents* are its views.

- [ ] **Step 3: The fragment**

`changelog.d/what-agnes-remembers.md`:

```markdown
### Changed
- **One page for what Agnes remembers.** *What Agnes remembers* (`/me/memories`) shows your own notes under
  **About you** and the organisation's memory items you receive under **From your organisation**; the old
  *Items you receive* address, `/memory/items`, opens it. An agent's owner also finds the notes their agents
  are waiting on there, under **Your agents**. A note waiting for you can be edited before you save it, and
  a removed note can be deleted for good.
- **Remember things about me has a third choice, Save what I tell Agnes automatically.** It saves what you
  tell Agnes about yourself in a conversation at once. Notes Agnes finds in finished conversations still
  wait for you, whatever you choose.
- `GET /api/me/memory/notes` takes `q` and `limit`, and a row's `agent_id` is null for a person without a
  default agent.

### Added
- `GET` and `PATCH /api/me/memory/notes/{id}` (with the `promote` action), `DELETE
  /api/me/memory/notes/{id}?erase=true` (delete a note that is not in use for good), `POST
  /api/me/memory/notes/{id}/promotion-draft`, and `GET` and `PUT /api/me/memory/settings`.
- `agnes memory notes show|edit|approve|restore|delete`, `agnes memory notes suggest --from <id>`,
  `agnes memory notes list [TERM] --limit` and `agnes memory settings`.
- An admin's person page shows that person's personal-memory counts and can erase their personal memory.
```

- [ ] **Step 4: The lanes**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py tests/test_web_guide_skill_sync.py -q
.venv/bin/pytest tests/db_pg/test_me_memory_notes_pg.py tests/db_pg/test_personal_capture_pg.py tests/db_pg/test_memory_promotion_route_pg.py tests/test_memory_page_routes.py -q
.venv/bin/pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_declared_actions.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
pnpm --dir web check
```

Expected: all pass. `tests/db_pg/test_memory_promotion_route_pg.py` is M13's, and it must still pass: the façade is untouched. `app/web/router.py` and `app/web/spa.py` are broad files. If the impacted lane refuses to target the diff, run every test file named in Tasks 1-8 by path and stop there.

- [ ] **Step 5: The company-brain benchmark (gated)**

CBB's "personal stays personal" gate and its isolation gates cover these routes. Running it is **gated on Jordan Burger approving the spend and a working bench key**; bench runs are paused for budget until 2026-11-01. Without both, record the deferral in the PR and keep it in draft.

- [ ] **Step 6: Commit, push, open the PR**

```bash
git add app/user_docs/ app/initial_workspace_default/.claude/skills/agnes-web-guide/references/user-pages.md src/_builtin_marketplace/plugins/agnes-analyst/skills/agnes-web-guide/references/user-pages.md GLOSSARY.md changelog.d/what-agnes-remembers.md
git commit -m "docs(memory): guide, glossary and changelog for What Agnes remembers"
git push -u origin HEAD
```

Open the PR with `Refs #3258`, `Refs #3113` and `Refs TEAG-293`, and tag Zdenek Srotyr for review. List in its body:
- **Each test's exception:**
  - Task 1: exception 2, plus M9's test pinned to the hold being off;
  - Task 2: basic coverage and exception 2;
  - Task 3: basic coverage and exception 2;
  - Task 5: basic coverage;
  - Task 6: basic coverage and exception 2;
  - Task 7: re-pointed tests, two basic-coverage tests and the deleted copy tests.
- **The seven rulings**, each with its cost-if-wrong line.
- **The spec decisions of 2026-10-14** this PR implements.
- **One request to M13's owner:** drop `link_id` and `signal_id` from the façade's `agent.memory.promote` audit row (Ruling 3).
- **The screenshots and outputs** of Task 7 Step 6 and Task 8 Step 4.
- **The CBB result, or its deferral.**

Do not arm auto-merge until Zdenek approves.

## Self-review

- **Spec coverage.**
  - §11 *Web, person* and U8: Tasks 6 and 7. The page has *About you* (Waiting for you, Active, Removed, the setting) and *From your organisation* (received, dismiss, report), and `/memory/items` redirects.
  - §11 *REST, person*, as decided on 2026-10-14: Tasks 2 and 3. List filtered by `status`, get, add (shipped), approve, edit-then-approve (`approve` with `content`), edit, archive, restore, promote and its draft (M13's service), and delete (`erase=true`); settings get and put. `/api/memory/received*` is unchanged.
  - §11 *CLI*: Task 5 for the personal commands, with the compatibility rules of 2026-10-14; Task 8 for `agnes admin user memory`. No `--scope` flag anywhere.
  - §11 *MCP*: no tool; Task 4 classifies every new path `_EXEMPT`.
  - §11 *Web, admin*: Task 8 (Ruling 6).
  - §11 *User docs*: Task 9.
  - Q8: Ruling 1 and Tasks 1, 3 and 7. Three choices, default `propose` (M11's server default); the wording follows `automatic_capture`.
  - The U5 hold: Task 1 makes it one constant and leaves M9a's agent router alone.
  - §5.5: *Your agents* (decided 2026-10-14), Task 7, through the façade. U18 holds at M9a's writer, so the page renders the rows as they come.
  - §6 hard erase from the person's side: Task 2 (`erase_note`).
  - §9 promotion from the person's routes: Tasks 2 and 3, over M13's `promote_note` and `draft_statement`, with no link or signal id in the audit row (Ruling 3).
- **No parallel service.** Every promotion step calls M13: `promote_note`, `draft_statement`, `promotion_available`, `latest_for_items`, `organization_statements_for`, `_promotion_out` and `_PROMOTION_REFUSALS`. The page reuses M13's `PromoteNoteDialog`, its marks and its organisation line.
- **Placeholders.** Two names are checked in the step that uses them: `_in_budget_ids`'s M11 signature, and the audit table's column name. The `MemoryControls` JSX stands for unchanged lines `:59-80`, and the step says to write them out.
- **Type consistency.**
  - `personal_reader`, `personal_notebook`, `_own_note`, `_note_rows`, `_audit_note`, `apply_note_action` and `erase_note` are defined in Task 2 and used in Task 3.
  - `automatic_capture_state` is defined in Task 1 and used in Task 3.
  - `MemorySettingsOut.automatic_capture` uses the same three literals as `CaptureState`.
  - The web `CaptureState` derives from `MemorySettingsOut`, `WriteMode` from `MemorySettingsIn`, and `PromotionDraft` from M13's `PromotionDraftOut`.
  - `NoteRow` extends M13's `MemoryRow` and `NoteListResponse` extends its `MemoryListResponse`, so `promotion`, `organization_statement`, `can_suggest` and M9's `added_automatically` reach the page without a second serializer.
- **Not in M14:**
  - one allocator and renderer, personal items in named agents' private sessions, and origin labels on `knowledge_search` hits (M12);
  - the per-agent opt-in for personal memory on someone else's agent (U6, M12);
  - a memory panel in the `/agents` builder (when `/agents` gets its React head);
  - lifting the U5 hold (a one-line PR after Zdenek's re-review).
