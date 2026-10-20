# M12 One allocator and renderer: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every chat session gets its memory from one selection, cut by one 15,000-token budget shared by the organisation's items, the person's notes and the agent's notes, and written by one renderer, the same way on both chat providers.

**Architecture:** A pure allocator (`src/corporate_memory/allocation.py`) splits a live `memory:` budget across three ranked lists. One module (`app/chat/session_memory.py`) decides who a session is for and selects all three lists. One renderer (`src/memory_rules.py`, already shared with the CLI) writes the three rule files. The engine tarball and the native workdir call the same function, and the four copies of today's helpers are deleted.

**Tech stack:** Python 3.13, FastAPI, Postgres app-state (Alembic), the existing `memory_items` store with `MemoryReader`.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md) §7, §8.1–§8.4, §13, §14 (M12 row), §16, §18 Q1, Q3, Q6. Outline this replaces: [`2026-10-14-unified-memory-m12-one-allocator.md`](2026-10-14-unified-memory-m12-one-allocator.md); its rulings stand unless this plan names a change.

## In plain words

Today a chat session gets memory from three separate places, each with its own size limit:

- the organisation's approved knowledge, capped at 6,000 tokens (`km_approved.md`);
- the person's own notes, capped at 24,000 characters (`agnes_memory.md`), and only when they chat with their default agent;
- a named agent's notes, capped at 24,000 characters (`agent_memory.md`).

Nobody decides how the three compare. M12 gives them one shared budget of 15,000 tokens (40% organisation, 40% personal, 20% agent). Whatever one part doesn't use goes to the others. Example: a person with no notes chatting with their default agent gets up to 15,000 tokens of organisation knowledge instead of 6,000.

M12 also lets a person's notes follow them to named agents, under three conditions:

- the agent is one they own; or
- they turned their notes on for that agent and its owner did not refuse it;
- and in both cases, only in conversations that are theirs alone.

`knowledge_search` finds their notes and labels each hit "your note". `agnes pull` copies their notes to their laptop, and refuses to write the file anywhere git would commit it.

## Global constraints

- `Refs TEAG-293`, `Refs #3258`, `Refs #3113` in every PR body.
- No comments in code. No new environment variable, Terraform variable or secret.
- Configuration is four keys in a new `memory:` section, read on every call:
  - `rules_budget_tokens`, default `15000`;
  - `rules_share_organisation` `0.4`, `rules_share_personal` `0.4`, `rules_share_agent` `0.2`.
- Postgres-only app state. Exactly one Alembic revision, in PR 2. No `src/db.py` step. The frozen DuckDB `agents` repo refuses `callers_personal_memory = False` with `RequiresPostgresBackend`, the way `src/repositories/agents.py:56` refuses `graph_mode`.
- Cost is `ceil(len(rendered text) / 4)` tokens, the same estimate `token_estimate` (`src/corporate_memory/delivery.py:66`) already uses. A note is costed as its whole rendered line.
- A note line is `- [id] (YYYY-MM-DD) text`. The date is `observed_at`. This applies to personal and agent notes alike.
- The memory isolation sweep (`tests/db_pg/test_memory_isolation_sweep_pg.py`) stays green. Its `OWNER_READS` grows only by the two owner reads named in PR 3.
- No paid benchmark or eval run.

## Where a captured item lands today (the capture side)

The brief asked for every place that today decides where a captured item lands. There is no single dispatcher. A conversation's signals pass through these deciders, in this order:

| Step | Where | What it decides |
|---|---|---|
| 1 | `src/session_analysis/prompt.py` + `signals.py::parse_knowledge_signals` | The model labels each signal `user_taught`, `user_corrected`, `source_gap`, `knowledge_missing` or `user_stated_self`. It caps them at 5 organisation and 3 personal per conversation. |
| 2 | `src/corporate_memory/capture.py::_drafts` | Splits the signals three ways:<ul><li>personal → the personal pass;</li><li>`knowledge_missing` → an empty-statement draft;</li><li>anything else → the organisation draft.</li></ul>An organisation draft the model marks `audience_hint=personal` is **dropped** (`personal_audience`). |
| 3 | `capture.py::capture_signals`, `_stays_with_agent` | Stores organisation rows, tagged with `agent_id`. An org-wide lesson with no personal data, captured in a named agent's conversation, is also stored as an `agent_capture` row (ruling A1(b)). |
| 4 | `personal_capture.py::personal_owner`, `agent_capture.py::capturing_agent` | Checks switches, origin, co-session, `memory_off`, the person's setting and the agent's write mode. |
| 5 | `agent_capture.py::_route_batch`, then `personal_capture.py::_route_batch` | Two near-identical loops: de-duplicate, skip declined, `write_memory`, mark routed. **Agent lesson** or **personal note**. |
| 6 | `app/api/agent_memory.py::write_memory` + `capture_gate.py::Gate` | The one write sink. Decides pending or active (Ask/Auto/Off, then the model check). |
| 7 | `improvement_agent.py::_Run.handle`, `_target_kind`, `_gap_route` | Sends each organisation signal to one of:<ul><li>a **company/domain memory** proposal;</li><li>a **source gap** (`fix` → the metric owner, #4899; `knowledge` → the admins);</li><li>held, or no change.</li></ul>`knowledge_missing` is skipped here. |
| 8 | `review.py::auto_apply_if_allowed` → `policy.py::policy_decision` | Organisation auto-apply or review. |
| 9 | `conflict_owner.py::conflict_owner` + `company_decisions/memory_conflicts.py::file_for_proposal` | A contradiction goes one of two ways (#4960):<ul><li>it auto-resolves when the author owns every domain involved;</li><li>otherwise the item is marked disputed and a **decision request** goes out.</li></ul> |
| 10 | `memory_open_questions_pg.py` + `open_questions.py::_all_groups` | **Open questions** are a read-time view over `knowledge_missing` rows. Nothing writes them. |
| 11 | `admin_queue_items_pg.py`, `metric_owner_notify.py` | Decides at read time, not on write, whether a fix gap lands in the metric owner's Inbox or the admins'. |

Gaps the map found:

- The `personal_audience` drop in step 2: a statement the organisation pass sees as personal is thrown away, not offered to the person.
- `user_stated_self` with no eligible owner is skipped with no outcome row, so the capture ledger can't show it.
- A contradiction that *attaches* to an existing proposal never files a decision request (only `_write` does).

**This is not what the spec calls M12's allocator.** Spec §8.2 and §14 define M12's "one allocator" on the delivery side, as the token budget. Ruling R1 below asks which one M12 should be. This plan builds the spec's delivery allocator in PRs 1–3. It offers the capture-side single dispatcher as an optional PR 4, which needs no migration and can run in parallel.

## What changed on main since the outline

- **The native window is closed.** `app/chat/session_context.py` (2026-10-16, 2026-10-19) already writes `agnes_memory.md` on the `docker` provider. It is a second copy of the `kai.py` helpers (`_active_notes_in_budget`, `_user_memory_agent`, `_user_memory_members`). M12 deletes both copies.
- **Notes are budgeted in five places, not three:**
  - `_in_budget_ids` (`agents_admin.py:2530`);
  - `_notes_a_new_conversation_would_load` (`user_memory.py:356`);
  - `read_notebook` (`scripts/bench_memory/agnes.py:219`);
  - `kai.py:1661`;
  - `session_context.py:148`.
- **`BUNDLE_TOKEN_BUDGET` lives in `app/api/memory.py:22`** (`build_agent_bundle`), not in `delivery.py`.
- **`support_counts` and `recent_use_counts` are repository methods** (`memory_items_pg.py:358`, `memory_item_usage_pg.py:102`).
- **`MemoryReader.for_principal` does not exist.** No task here needs it.
- **No Private Conversation check exists.** The user-memory gate is `session_agent_in_scope` (`user_memory.py:107`), which tests co-session, Slack thread, profile, default agent and owner, but not origin.
- **Agent notes render differently today:** `- **date** — text`, no id, `created_at`. Personal notes show `created_at`, not `observed_at` (`user_memory_rules.py:113`).
- **Two names are taken.** `within_budget` exists in `app/chat/sandbox_uploads.py` and `record_delivery` in `app/chat/turn_record.py`. This plan uses `fit_in_budget` and `record_memory_delivery`.
- **`km_decisions.md` has its own budget** (`company_decisions.bundle_token_budget`, default 4,000). It stays outside the allocator (R6).
- **`/admin/server-config` also needs per-field entries** in `app/api/server_config_layout.py`.
- **Migration head is `0366_agent_schedule_proposals`.**
- **#5014 is open.** It touches the isolation sweep, `foundation_tools.py` and `scripts/bench_memory/`. Whichever lands second rebases.

## Pull requests

| PR | Contents | Migration | Behaviour change |
|---|---|---|---|
| **1** | Allocator, `memory:` settings, Private Conversation, one selection, one renderer, both providers, delete duplicates | none | Organisation-only sessions get up to 15,000 tokens. Notes reach the person's **own** named agents in private conversations. Schedules and agent-key runs on the default agent stop receiving notes. |
| **2** | `agents.callers_personal_memory`, `user_memory_agent_optins`, opt-in route + CLI, owner flag on `PUT /api/v1/agents/{id}` | **one** | A caller can turn their notes on for someone else's agent. The owner can refuse. |
| **3** | `knowledge_search` over notes with origin labels; `GET /api/memory/bundle?include=personal`; `agnes pull` writes `agnes_memory.md` behind a verified `.gitignore` | none | Notes searchable; notes on the laptop |
| 4 (optional, R1) | `route_signal`: one capture dispatcher replacing the two `_route_batch` loops, with an outcome row for every signal | none | The `personal_audience` drop is offered to the person. Every signal has a recorded fate. |

Each PR merges on its own and leaves the product working. PR 2 depends on PR 1's `SessionMemoryContext`. PR 3 depends on PR 1's selection. PR 4 is independent.

## Review focus

1. **A conversation that stops being private** must not receive the person's notes at its next spawn, on either provider:
   - shared, or driven by someone else (`foreign_driver`);
   - a co-session, a Slack thread or a Slack-routed agent;
   - a schedule, an agent key, or started without memory;
   - the person's setting is off.
2. **Mistyped budget settings** never exceed the budget and never raise: negative, `NaN`, a string, `1e12`, all zero, shares summing above 1.
3. **Someone else's agent:** notes reach it only when the caller opted in and the owner has not refused, including an opt-in made before the owner refused (PR 2).
4. **An analyst workspace that is a git repository:** the notes file is never staged, and a tracked file is never overwritten (PR 3).
5. **A note approved after the conversation started** is never picked up mid-conversation (the engine refetches its tarball on every respawn).

---

## PR 1: one allocator, one selection, one renderer

### Task 1: The allocator and the `memory:` settings

**Files:**
- Create: `src/corporate_memory/allocation.py`
- Modify:
  - `app/instance_config.py` (add `get_memory_rules_budget`);
  - `config/instance.yaml.example` (a commented-out `memory:` block, defaults shown);
  - `app/api/admin.py` (`_KNOWN_FIELDS`, `_STATIC_EDITABLE_SECTIONS`, `_SECTION_BASELINE_EFFECT["memory"] = "live"`);
  - `app/api/server_config_layout.py` (four field entries beside `company_decisions.bundle_token_budget`).
- Test: `tests/corporate_memory/test_allocation.py` (exception 3, non-obvious logic)

**Interfaces:**
- Produces:
  - `RulesBudget(total: int, organisation: float, personal: float, agent: float)`, a frozen dataclass;
  - `RulesBudget.from_settings(raw: Mapping[str, Any]) -> RulesBudget`;
  - `SCOPES = ("organisation", "personal", "agent")`;
  - `greedy(ranked: Sequence[T], cost: Callable[[T], int], limit: int) -> list[T]`;
  - `quota(budget: RulesBudget, scope: str) -> int`;
  - `allocate(budget: RulesBudget, ranked: Mapping[str, Sequence[T]], cost: Callable[[T], int]) -> dict[str, list[T]]`;
  - `get_memory_rules_budget() -> RulesBudget`.

`from_settings` clamps the values:
- the total to `[0, 200_000]` (non-numeric or `NaN` → 15,000);
- each share to `[0, 1]` (non-numeric or `NaN` → its default);
- then normalises the shares to sum to 1. All zero → defaults.

`allocate` follows outline Ruling 5. `quota` is each scope's guaranteed share; spare budget is split among the scopes that still have items, in proportion to their shares, then swept in the order organisation, personal, agent. Each scope's final pick is one `greedy` pass at its final limit.

- [ ] **Step 1: Write the failing tests**

  - `test_each_scope_gets_its_share`: 15,000 budget, three lists of 100-token items far over budget → 6,000 / 6,000 / 3,000.
  - `test_unused_share_flows_to_the_others`: no personal or agent items → organisation gets up to 15,000.
  - `test_one_scope_equals_one_greedy_pass`: `allocate` with only organisation items == `greedy(items, cost, 15000)`.
  - `test_mistyped_settings_never_exceed_the_budget`: parametrised over `{"rules_budget_tokens": -5}`, `"abc"`, `float("nan")`, `1e12`, all shares `0`, and shares `0.9 / 0.9 / 0.9`. Assert the sum of picked costs ≤ `budget.total` and no exception.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/corporate_memory/test_allocation.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `allocation.py` and `get_memory_rules_budget()`. The getter reads `get_value("memory", key, default=...)` inside the function.
- [ ] **Step 4: Run** the same command → PASS. Run `.venv/bin/pytest tests/test_admin_server_config*.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(memory): one rules budget shared across organisation, personal and agent`.

### Task 2: Who a session's memory is for

**Files:**
- Create: `app/chat/session_memory.py`
- Modify: `app/chat/user_memory.py` (`session_agent_in_scope` becomes a call to the new context)
- Test: extend `tests/db_pg/test_chat_user_memory_pg.py` (exception 2, isolation)

**Interfaces:**
- Consumes:
  - `effective_origin` (`src/source_access/session_origin.py:97`);
  - `memory_reader_ids`, `memory_audience_is_public` (`agent_profile.py`);
  - `chat_user_memory_available`, `memory_on_for`, `personal_mode` (`user_memory.py`);
  - `is_artifact_bound`, `is_action_mode_session`, `narrows_the_caller`.
- Produces:
  - `PRIVATE_ORIGINS = frozenset({"session", "user_pat", "slack_dm"})`;
  - `SessionMemoryContext(person_id: str | None, agent: dict | None, agent_id: str | None, personal_user_id: str | None, agent_reader_ids: list[str], agent_shared_only: bool, as_of: datetime | None, write_mode: str | None)`, a frozen dataclass;
  - `context_for_session(session) -> SessionMemoryContext | None`;
  - `is_private_conversation(session) -> bool`;
  - `personal_allowed_on(agent: dict, person_id: str) -> bool`.

Rules:
- `personal_user_id` is set only when all of these hold:
  - the session is a Private Conversation (not a co-session, one reader, `effective_origin` in `PRIVATE_ORIGINS`, not `memory_off`);
  - `chat_user_memory_available()`;
  - the person's mode is not `off`;
  - `personal_allowed_on(agent, person)` is true.
- In PR 1, `personal_allowed_on` means the default agent, or an agent the person owns. PR 2 adds the opt-in.
- `agent_id` is set only for a named agent (Ruling 8a).
- An artifact companion or action-mode session gets `personal_user_id=None`.
- A profiled session gets notes read-only, with no recipe.
- A deleted agent, or one the identity resolver cannot narrow, returns `None`.

- [ ] **Step 1: Write the failing tests** in `test_chat_user_memory_pg.py`:
  - `test_notes_reach_only_private_conversations`, parametrised over:
    - origin `schedule`, `shared`, `foreign_driver`, `slack_routed`;
    - a co-session, a Slack thread;
    - `memory_off`, mode `off`, the switch off.
  
  Each asserts `context.personal_user_id is None`. One positive case (`session` on the default agent) asserts it equals the owner.
  - `test_own_named_agent_gets_notes_default_agent_gets_no_agent_id`.
  - `test_someone_elses_agent_gets_no_notes_before_pr2`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py -q` → new tests FAIL.
- [ ] **Step 3: Implement** `session_memory.py`, and re-point `session_agent_in_scope` callers (`_resolve_caller` keeps its refusal codes).
- [ ] **Step 4: Run** → PASS. `test_a_callers_note_reaches_only_that_callers_runs` still PASSES.
- [ ] **Step 5: Commit** `feat(memory): a Private Conversation decides who receives personal notes`.

### Task 3: One selection

**Files:**
- Modify:
  - `src/corporate_memory/delivery.py`: split `core_set` into `rank_items(items, *, support, recent_use) -> list` and `fit_in_budget(ranked, limit) -> list`; `core_set` keeps its signature as `fit_in_budget(rank_items(...), budget_tokens)`; `agent_bundle` gains `ranked_only: bool = False`.
  - `app/chat/session_memory.py`: add `select_session_memory`.
  - Callers: `app/api/agents_admin.py::_in_budget_ids`, `app/chat/user_memory.py::_notes_a_new_conversation_would_load` and `scripts/bench_memory/agnes.py::read_notebook` move onto `note_tokens` / `within_share`.
- Delete:
  - `_MEMORY_BUDGET_CHARS` and `select_in_budget` (`agent_profile.py`);
  - `BUNDLE_TOKEN_BUDGET` (`app/api/memory.py`), replaced by the organisation path calling `allocate` with only organisation items.
- Test: extend `tests/db_pg/test_chat_user_memory_pg.py` and `tests/db_pg/test_sharepoint_derived_content_pg.py` (basic coverage + exception 2)

**Interfaces:**
- Consumes: Task 1's `allocate`, `quota`; Task 2's `SessionMemoryContext`; `memory_notes_repo().list_active(reader=)`; `readable_agent_memories(reader_scopes(ids), notes)`.
- Produces:
  - `SessionMemory(organisation: list[dict], personal: list[dict], agent: list[dict], budget: RulesBudget)`;
  - `select_session_memory(ctx: SessionMemoryContext, *, now: datetime | None = None) -> SessionMemory`;
  - `note_tokens(note: dict) -> int`, the cost of the rendered line;
  - `within_share(notes: list[dict], scope: str) -> list[dict]`, the guaranteed share without flow (Ruling 7), used by the admin count and the composer.

Notes:
- Notes are read newest first and filtered by `activated_at <= ctx.as_of`.
- They pass the SharePoint filter through `readable_agent_memories(reader_scopes([person]), ...)`.

- [ ] **Step 1: Write the failing tests:**
  - `test_selection_lets_agent_take_what_personal_leaves`;
  - `test_note_approved_after_start_is_not_selected`;
  - `test_a_note_whose_files_the_reader_cannot_open_is_not_admitted`, modelled on `test_an_agent_note_carries_its_session_files_and_the_owner_view_follows_them`, which keeps passing.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py tests/db_pg/test_sharepoint_derived_content_pg.py tests/corporate_memory/test_delivery.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(memory): one selection for organisation items, personal and agent notes`.

### Task 4: One renderer

**Files:**
- Modify:
  - `src/memory_rules.py` (importable by the CLI wheel; no `app.` imports);
  - `app/chat/user_memory_rules.py` (keeps the two recipes, adds `personal_recipe(write_mode: str | None) -> str`, and becomes a thin call).
- Delete: `_AGENT_MEMORY_HEADER`, `_memory_date`, `_rendered_memories_with_count`, `render_memories` (`agent_profile.py`).
- Test: extend M8's date test in `tests/test_user_memory_rules.py` (an extended test: one note whose `observed_at` and `created_at` differ, and the line shows `observed_at`).

**Interfaces:**
- Produces, in `src/memory_rules.py`:
  - `USER_NOTES_PATH = ".claude/rules/agnes_memory.md"` and `AGENT_NOTES_PATH = ".claude/rules/agent_memory.md"`;
  - `NOTES_HEADER`, which says notes are data, and gives the precedence rule once (Ruling 9);
  - `note_line(note: Mapping) -> str`;
  - `render_personal_notes(notes, *, recipe: str = "") -> str | None`;
  - `render_agent_notes(notes) -> str | None`, fenced in `<agent_notes>`;
  - `render_memory_files(selection, *, recipe: str = "") -> dict[str, str]`, keyed by rule-file path (organisation files from `render_rule_files`, plus the two note files when non-empty);
  - `is_server_memory_path(path: str) -> bool`.
- `km_approved.md`'s header states provenance only.

- [ ] **Step 1:** Extend the date test → FAIL (line shows `created_at`).
- [ ] **Step 2:** Implement, and port `tests/test_agent_memory_materialize.py`'s renderer assertions to `render_agent_notes`.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_user_memory_rules.py tests/test_agent_memory_materialize.py tests/test_memory_rules*.py -q` → PASS.
- [ ] **Step 4: Commit** `feat(memory): one renderer for every memory rule file`.

### Task 5: Delivery on both providers, and the duplicates removed

**Files:**
- Modify:
  - `app/chat/session_memory.py`: add `render_session_memory(session) -> dict[str, bytes]` and `record_memory_delivery(session, selection) -> None`. Only organisation items are recorded (Ruling 12).
  - `app/api/kai.py`: one `_session_memory_members(session, owner)` replaces `_memory_rule_members`, `_user_memory_*`, `_active_notes_in_budget`, `_agent_row` and the agent-notes member at `_AGENT_MEMORY_ARCNAME`.
  - `app/chat/session_context.py`: the same call replaces its copies at :146–:198 and :515.
  - `app/chat/manager.py`: `_materialize_session_memory(session, session_dir)` replaces the `materialize_memories` call at :4542, and writes into the session's own `.claude` per Ruling 14.
  - `app/chat/memory_rules.py`: reduced to the organisation-only workspace convergence, which calls `allocate` with organisation items only.
- Delete:
  - `materialize_memories` (`agent_profile.py`);
  - `AGENT_MEMORY_FILENAME` (`workdir.py:36`) and `_AGENT_MEMORY_ARCNAME` (`kai.py:1196`);
  - `tests/test_kai_workspace_user_memory.py`, whose arcname case is re-pointed.
- Port:
  - `tests/test_agent_memory_materialize.py`'s three containment tests and the spawn-ordering test move to `_materialize_session_memory`;
  - `tests/test_corporate_memory_chat_delivery.py` is re-pointed at `record_memory_delivery`.
- Test: `test_both_providers_ship_the_same_memory_files` in `tests/db_pg/test_chat_user_memory_pg.py` (exception 2). Assert that `_session_memory_members` and the native writer produce identical bytes at identical paths for one session, and that no note file lands in the shared `workspace/.claude`.

- [ ] **Step 1:** Write the parity test → FAIL.
- [ ] **Step 2:** Implement, delete, port.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py tests/db_pg/test_agent_memory_caller_scope_pg.py tests/db_pg/test_memory_isolation_sweep_pg.py tests/test_agent_memory_materialize.py tests/test_corporate_memory_chat_delivery.py -q` → PASS. `test_a_shared_caller_gets_only_their_own_notes_until_the_owner_shares` passes with only its `_notebook` helper re-pointed.
- [ ] **Step 4: Run** `grep -rn "select_in_budget\|_MEMORY_BUDGET_CHARS\|BUNDLE_TOKEN_BUDGET\|_user_memory_members\|AGENT_MEMORY_FILENAME" app src scripts cli` → no hits.
- [ ] **Step 5: Commit** `feat(memory): both chat providers deliver memory through one path`.

### Task 6: PR 1 docs and checks

- [ ] `app/user_docs/chat-memory.md` and `agents.md`: which agents and conversations get your notes.
- [ ] `docs/corporate-memory-v2.md`: the budget section.
- [ ] `docs/cloud-chat.md`: both providers.
- [ ] `GLOSSARY.md` through `agnes-domain-language`: User Memory redefined; Private Conversation added, distinguished from Conversation without memory.
- [ ] `changelog.d/memory-one-allocator.md`, under `### Changed`:
  - organisation memory may now use up to 15,000 tokens when no notes compete;
  - notes reach your own named agents;
  - scheduled runs and agent-key runs no longer receive personal notes;
  - the `memory:` settings.
- [ ] C4: `python3 scripts/c4.py show` for the chat memory component. Update only if a relationship changed, then `python3 scripts/c4.py generate`.
- [ ] Run `python3 scripts/verify_syncmap.py`, then `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`, then `--lane impacted`.
- [ ] Run `/agnes-review --adversarial` and fix its findings. Open the PR non-draft only after it passes; do not arm auto-merge.

## PR 2: the caller's opt-in and the owner's refusal

### Task 7: Storage

**Files:**
- Create: `migrations/versions/0367_memory_agent_optins.py`, plus a `migrations/shipped/` marker, renumbered with `scripts/dev/renumber_migration.py` right before queueing.
- Modify:
  - `src/db_pg.py` (the column, plus a `UserMemoryAgentOptin` model);
  - `src/repositories/agents_pg.py` (the column);
  - `src/repositories/agents.py` (DuckDB refuses `False`);
  - `src/repositories/user_memory_settings_pg.py` (`agent_opt_in(user_id, agent_id) -> bool`, `set_agent_opt_in(user_id, agent_id, on: bool) -> None`);
  - `src/repositories/memory_notes_pg.py::erase_user` (also deletes opt-ins).
- Schema:
  - `agents.callers_personal_memory BOOLEAN NOT NULL DEFAULT TRUE`;
  - `user_memory_agent_optins(user_id, agent_id, created_at)`, PK `(user_id, agent_id)`, with both FKs `ON DELETE CASCADE`.
- Test: extend `tests/db_pg/test_migrations*.py` per the migration test convention (exception 3).

### Task 8: The rule, the route and the CLI

**Files:**
- Modify:
  - `app/chat/session_memory.py::personal_allowed_on`: add `or (agent.callers_personal_memory and agent_opt_in(person, agent))`.
  - `app/api/agents_admin.py`: `PUT /api/v1/agents/{id}` accepts `callers_personal_memory`.
  - `cli/commands/agent.py`: `agnes agent update --callers-personal-memory on|off`, and `agnes agent personal-memory <agent> [on|off] [--json]`.
  - `src/audit_events.py`, `src/audit_posture.py`, `docs/api-reference.md`, the MCP `_EXEMPT` list.
- Create: `app/api/agent_personal_memory.py`:
  - `GET` and `PUT /api/v1/agents/{agent_id}/personal-memory` → `{own_agent, owner_allows, opted_in, delivered}`;
  - audited as `agent.personal_memory.set`;
  - `409 own_agent`, `409 owner_refused`, `403` from a sandbox token.
- Test: `tests/db_pg/test_agent_personal_memory_pg.py`:
  - basic coverage: on, `own_agent`, `owner_refused`, sandbox `403`;
  - exception 2: `test_opt_in_before_refusal_stops_delivery`.

PR 2 also gets a changelog fragment, a user-docs line in `agents.md`, and the same review and lane steps as Task 6.

## PR 3: notes in search and on the laptop

### Task 9: `knowledge_search` over notes

**Files:**
- Modify:
  - `src/corporate_memory/search.py` (`rank_notes(notes, query) -> list[dict]` with `rank_items`'s scoring);
  - `app/chat/session_memory.py` (`search_notes(ctx, query) -> list[dict]` over the session's admitted notes);
  - `app/api/knowledge_search.py` (every `knowledge` hit gains `origin` ∈ `organisation | personal | agent` and `origin_label` ∈ `organisation | your note | agent note`; `_result_web_path` routes by origin);
  - the MCP tool docstring (`foundation_tools.py:2197`);
  - the OpenAPI snapshot.
- Test: extend `tests/db_pg/test_memory_isolation_sweep_pg.py` deliberately. `OWNER_READS` gains `GET /api/knowledge/search` and `GET /api/memory/bundle?include=personal`. A second person and the admin still receive no personal row. Basic coverage: `test_search_finds_own_note_labelled_and_records_no_usage`.

### Task 10: Personal notes in `agnes pull`

**Files:**
- Modify:
  - `app/api/memory.py`: `GET /api/memory/bundle?include=personal` → `build_personal_bundle(user, request)`. It uses `context_for_request`, keeps `organisation_subject`, clears `agent_id`, and refuses a sandbox token on someone else's agent.
  - `cli/lib/pull.py`: call the writer; refusals go into `PullResult.errors`.
- Create: `cli/lib/personal_rules.py::write_personal_rules(workspace: Path, text: str) -> str | None`. It:
  - writes `<workspace>/.claude/rules/agnes_memory.md` behind a nested `.claude/rules/.gitignore` it owns;
  - verifies with `git check-ignore` and `git ls-files`;
  - refuses when the file is tracked or not ignored;
  - never writes the user-scope rules directory.
- Test: `tests/test_personal_rules_git.py` (exception 2), with a real temporary git repo:
  - `git add -A` never stages the file;
  - a later `!agnes_memory.md` re-include is refused;
  - a tracked file is refused and not overwritten;
  - no repository at all writes the file.

PR 3 also gets a changelog fragment, `app/user_docs/chat-memory.md` (search labels, laptop copy), and the same review and lane steps.

## PR 4 (optional, ruling R1): one capture dispatcher

### Task 11: `route_signal`

**Files:**
- Create: `src/corporate_memory/signal_routing.py`:
  - `Destination = Literal["personal_note", "agent_lesson", "organisation", "open_question", "dropped"]`;
  - `route_signal(draft, *, owner, agent) -> Destination`, which reproduces steps 2–4 of the capture map as one pure function;
  - `route_batch(rows, *, notebook: Literal["personal", "agent"], ...)`, which replaces both `_route_batch` loops.
- Modify:
  - `capture.py::_drafts` and `capture_signals` call `route_signal`;
  - a `personal_audience` draft with an eligible owner becomes a personal draft instead of a drop;
  - every skipped `user_stated_self` writes a `SignalDrop("no_personal_owner")`.
- Test: extend `tests/db_pg/test_personal_capture_pg.py` (exception 1, the replayed `personal_audience` drop) and `tests/corporate_memory/test_capture.py` (one row per destination, plus the no-owner drop recorded).

Organisation routing after capture (improvement agent, source gaps, decision requests) stays where it is. Those already have one dispatcher each and different owners.

## Rulings

Three questions need an answer. The rest are settled on the conservative default unless someone objects.

**Questions**

- **R1: Which "allocator" is M12?** The spec's M12 decides *what reaches a conversation*: one shared token budget at delivery. The brief described something else: *where a captured item lands* (personal note, agent lesson, company memory, open question, source gap, decision request). Today those landing decisions sit in about a dozen places.
  - Example: someone says "I only care about EMEA numbers". Today the organisation pass may label that statement personal and throw it away, instead of offering it as the person's note.
  - Recommendation: M12 is the spec's delivery allocator (PRs 1–3). The capture-side single dispatcher is PR 4, small, with no migration. It fixes that drop and records a fate for every signal. Organisation routing (source gaps, decision requests) stays with its current owners.
- **R4: More organisation memory per conversation.** With one shared budget, a conversation with no notes gets up to 15,000 tokens of company knowledge instead of 6,000 (spec §8.2, "unused share flows").
  - Example: an instance with 300 approved items. A plain chat on the default agent goes from about 40 items to about 100. That means better recall, but every turn carries more prompt (mostly cached).
  - Recommendation: keep the flow, as the spec says.
  - Alternative: cap organisation at its 6,000 guaranteed share until measured.
- **R5: Merging without the paid re-measure.** The outline says a delivery change stays in draft until the B1/B2 and CBB benchmarks re-run. Paid runs are off until 2026-11-01 and need Jordan's OK.
  - Recommendation: PRs 1–3 merge on free checks: the lanes, the isolation sweep, and a local instance showing the rendered files before and after. Run the paid re-measure after 2026-11-01, only with Jordan's OK.
  - Alternative: hold PR 1 in draft until then.

**Settled on defaults**

- **R2:** Three PRs (four with PR 4) instead of one. Each merges on its own. Only PR 2 carries a migration.
- **R3:** Personal notes reach only conversations that are the person's alone (origin web chat, the person's own key, or a Slack DM). A scheduled run on the default agent, which receives notes today, stops receiving them (outline Ruling 2). This is the conservative side.
- **R6:** `km_decisions.md` keeps its own 4,000-token budget, outside the allocator.
- **R7:** Agent notes render like personal notes, `- [id] (date) text`, dated by `observed_at`. Today they have no id and show the save date.
- **R8:** `agnes pull` writes notes to the laptop (spec §18 Q6). It does so only behind a verified `.gitignore`, and refuses rather than risk a commit. It ships last (PR 3), so it can be dropped without touching PRs 1–2.

## Not in M12

- The web toggle for the opt-in (M14).
- Note-usage surfaces (M14).
- Dropping `agent_memories` (its own PR).
- Channel scopes.
- The paid B1/B2 and CBB re-measures (R5).
