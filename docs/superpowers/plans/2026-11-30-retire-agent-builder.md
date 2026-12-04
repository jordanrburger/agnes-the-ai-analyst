# Retire the agent builder: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the agent builder page with a one-click **+** that creates an agent which names itself, editing in the agent panel, and one Advanced settings page; then delete the builder.

**Architecture:** PR 1 adds the new flow behind the rollout switch `agent_builder_retired` (off: today's behaviour). Server: a fixed placeholder name `New agent` marks an agent that has not named itself yet; the setup turn renames it, a daily job removes untouched ones, a template-apply endpoint turns a template into proposals. Web: **+** creates directly, the compact panel gains name / schedule / add-to editing, `/agents/settings` renders the builder's sections without its chat. PR 2, after the switch has run on Keboola prod, deletes the builder and the switch.

**Tech Stack:** FastAPI + Postgres repositories, Alembic (no migration needed), React + TanStack Router + Vitest under `web/`, MCP tools in `app/api/mcp/foundation_tools.py`, Typer CLI in `cli/`.

**Spec:** `docs/superpowers/specs/2026-11-30-retire-agent-builder-design.md` (read it first). Artifact with the approved screens: `https://artifacts.agnes.keboola.systems/p/Vpo35FjDrpqo_1ATvadAg2Y8` (v6).

## Global Constraints

- One rollout switch `agent_builder_retired`, `purpose="rollout"`, `default=False`, `introduced="2026-11-30"`, `issue=<ticket number>`, config keys `("features", "agent_builder_retired")`, `effect="live"`, `category="product"`, `editable=True`.
- The new **+** flow needs `agent_chat_setup` too. With `agent_builder_retired` on and `agent_chat_setup` off, **+** keeps today's name dialog (`NewAgentDialog`); everything else of PR 1 still applies.
- Placeholder name: exactly `New agent` (constant `PLACEHOLDER_AGENT_NAME` in `src/agent_chat_setup/names.py`). A name the person set is never replaced by the agent.
- Self-chosen names: at most 40 characters (the builder's Name limit), one line.
- Untouched-agent cleanup: name still `New agent`, created more than 24 hours ago, and none of: a user message or channel thread (`agent_was_used`), a run, a team channel, an own computer, `is_default`.
- Templates never attach data, connections or schedules directly: those become approval cards (`settings_change` / schedule proposal). Only role, instructions, tone, greeting (and the name, while it is the placeholder) are applied.
- No comments in code; one changelog fragment per PR in `changelog.d/`; user docs change in the same PR; glossary words from `GLOSSARY.md`.
- Every new route declares an authorization policy and audit posture (rule 7). REST × CLI × MCP stay in parity for the template-apply operation (rule 8).
- Local runs per `CLAUDE.local.md`: per task only the touched test files plus ruff (web: tsc, vitest, oxfmt, eslint); one local gate per branch before the first push; never `pytest tests/ -n auto` locally.

## Review Focus

1. **Two quick clicks on +** must create two agents, `New agent` and `New agent` with slugs `new-agent` and `new-agent-2`, and each must rename itself independently (slug uniqueness on rename). Test in Task 2.
2. **A person who renames the agent in the panel before answering** must keep their name: the agent's job answer must not overwrite it, and the cleanup job must not delete it. Tests in Tasks 2 and 3.
3. **An approval level of "Always ask"** must not turn the self-naming into a card: renaming away from the placeholder in the owner's own setup turn applies at once with Undo. Test in Task 2.
4. **A template applied to an agent shared with someone else, or by a scheduled run**, is refused (owner's live turn or the owner's REST call only). Test in Task 4.
5. **An old bookmark `/agents/build?open=<id>&section=schedules&schedule=<sid>`** lands on Advanced settings with that schedule open when the switch is on, and still opens the builder when it is off. Tests in Task 9.

---

## PR 1: the new flow behind `agent_builder_retired`

### Task 1: Ticket and rollout switch

**Files:**
- Modify: `app/switches.py` (new `Switch(...)` next to `simple_agents_list`, ~line 397)
- Modify: `app/instance_config.py` (getter `get_agent_builder_retired() -> bool`, next to the `simple_agents_list` getter ~1391)
- Modify: `app/web/spa.py` (`switches` dict ~2336: `"agent_builder_retired": get_agent_builder_retired()`)
- Modify: `web/src/bootstrap.ts` (zod field `agent_builder_retired: z.boolean().optional()` ~293)
- Modify: `app/api/admin.py` `_KNOWN_FIELDS` (~12693), `app/api/server_config_layout.py` (~5368)
- Modify: `tests/remote/test_admin_config.py` `SWEEP` (~605), `docs/feature-flags.md` (one row)

**Interfaces:**
- Produces: `get_agent_builder_retired() -> bool`; web `bootstrap.switches?.agent_builder_retired`.

- [ ] **Step 1:** Create the Linear ticket (team TEAG, title "Retire the agent builder", link the spec and the artifact) and note its number for `issue=`.
- [ ] **Step 2:** Add the `Switch` entry with the values from Global Constraints and a description: "On: + creates an agent at once and it names itself after its job; the agent panel edits name, schedules, data and skills; Advanced settings replaces the agent builder, and /agents/build redirects there. Off: the agent builder as before."
- [ ] **Step 3:** Wire getter, bootstrap dict, zod field, admin known fields, server-config layout, `SWEEP` entry and the feature-flags row.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_switches.py tests/test_feature_flags.py -q` → PASS; `pnpm --dir web exec tsc --noEmit` → no errors.
- [ ] **Step 5:** Commit `feat(agents): agent_builder_retired rollout switch`.

### Task 2: Placeholder name, job question and self-naming

**Files:**
- Modify: `src/agent_chat_setup/names.py` (`PLACEHOLDER_AGENT_NAME = "New agent"`, `def is_placeholder_name(name: str | None) -> bool`)
- Modify: `app/api/agents_admin.py` (`CreateAgentRequest.created_via: Literal["builder", "agents_plus"] | None`; in `_create_agent_profile` ~1272: when `created_via == "agents_plus"` and the name is blank, use `PLACEHOLDER_AGENT_NAME`)
- Modify: `src/agent_chat_setup/opening.py` (`seed_opening`: for a placeholder-named agent ask the job question even when `opens_ready()`; the check-before question still follows `opens_ready()`)
- Modify: `app/chat/agent_profile.py` (`SETUP_QUESTION_RAILS["new_agent_chat"]` and `OPENS_READY_RAILS`: one rail line)
- Modify: `app/api/agent_settings_changes.py` (own-setup handling: `name` and `role` count as own setup while the current name is the placeholder)
- Modify: `app/api/agents_builder_shared.py` (`_draft_slug_rename`: also follow the name when `before["name"]` is the placeholder, whatever the status)
- Test: `tests/test_agent_placeholder_name.py` (new)

**Interfaces:**
- Consumes: switch getter from Task 1; `agent_chat_setup.switch.available()`.
- Produces: `PLACEHOLDER_AGENT_NAME: str`, `is_placeholder_name(name) -> bool`; REST `POST /api/v1/agents {"created_via": "agents_plus"}` → `201 {id, name: "New agent", slug, status: "ready"}`.

- [ ] **Step 1: Write the failing tests** (use `shared_app` / `seeded_app`, Postgres):
  - `test_plus_create_gets_placeholder_ready`: POST `{"created_via": "agents_plus"}` → `name == "New agent"`, `status == "ready"`, slug `new-agent`; a second POST → slug `new-agent-2`.
  - `test_plus_opening_asks_job_even_when_opens_ready`: with `agent_opens_ready` on, the seeded opening contains the job question text `What should I do for you?` and no check-before list.
  - `test_own_setup_rename_from_placeholder_applies_at_once`: owner approval level `ask`; `change_agent_settings` in the owner's live setup turn with `{"name": "Pipeline Watch", "role": "Checks last night's loads"}` → status `applied`, Undo available, slug `pipeline-watch`.
  - `test_rename_after_named_follows_level`: same call when the name is no longer the placeholder → status `proposed` (card) under level `ask`; slug unchanged.
  - `test_person_name_is_kept`: owner renames to `Loads` via `PUT /api/v1/agents/{id}`; then the setup turn's `{"name": "Pipeline Watch"}` own-setup path is not taken (normal level rules apply).
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_agent_placeholder_name.py -q` → FAIL.
- [ ] **Step 3:** Implement the constant, the create branch, the opening branch and the own-setup rule. Rail text (EN, appended to the `new_agent_chat` rail and to `OPENS_READY_RAILS`): "- While your name is `New agent`, when the person tells you your job, save it and in the same `agent_settings_update` call set `name` to a short name for that job (two to four words, at most 40 characters, no quotes) and `role` to one line on what you do. Tell them the new name in one sentence and that they can rename you. Never rename yourself once your name is something else."
- [ ] **Step 4:** Run the test file → PASS; also `.venv/bin/pytest tests/test_agents_placeholder_slug_rename.py tests/test_agent_profile_greeting_tone.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(agents): New agent placeholder that names itself after its job`.

### Task 3: Remove untouched new agents after 24 hours

**Files:**
- Modify: `app/api/conversational_agents.py` (extract from `_undo_creation` ~423: `def agent_unused(agent_id: str, owner_id: str) -> bool` covering user message/channel thread, runs, team channels, own computer, `is_default`)
- Create: `app/services/new_agent_cleanup.py` (`def remove_untouched_new_agents(now: datetime) -> list[str]`)
- Modify: `app/worker/kinds.py` (`register_kind(JobKind(name="new-agent-cleanup", handler=..., lane=LIGHT_LANE, lease_seconds=_DEFAULT_LIGHT_LEASE_S, retry_in_seconds=None))`)
- Modify: `services/scheduler/__main__.py` (schedule `cron 30 3 * * *`, `use_pg()` gate, `_ENQUEUE_BODIES`, `jobs.append`)
- Modify: `tests/test_worker_kinds.py`, `src/chat_admin_categories.py`, `src/audit_posture.py` (`"new-agent-cleanup": "job.run"`), `docs/c4/MODEL.md` + `docs/c4/l3/worker/components.dsl`
- Test: `tests/test_new_agent_cleanup.py` (new)

**Interfaces:**
- Consumes: `is_placeholder_name` (Task 2).
- Produces: `agent_unused(agent_id, owner_id) -> bool` (Task 2 does not need it; `_undo_creation` now calls it).

- [ ] **Step 1: Write the failing tests:**
  - `test_removes_placeholder_agent_older_than_24h`: agent `New agent` created 25 h ago, unused → returned id, agent soft-deleted with the same audit action as creation undo.
  - `test_keeps_recent_or_used_or_renamed`: created 23 h ago; or with one user message; or renamed to `Loads`; or with a run → none removed.
  - `test_undo_creation_unchanged`: existing undo tests still pass (`tests/test_conversational_agents*.py` touched files only).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement: query the agents repo for placeholder-named, non-default, not-deleted agents with `created_at < now - 24h`, filter with `agent_unused`, delete through the same path `_undo_creation` uses (`refuse_undeletable`, soft delete, `delete_agent_profile`). Register the job kind and schedule.
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_new_agent_cleanup.py tests/test_worker_kinds.py -q` and the touched undo tests → PASS.
- [ ] **Step 5:** Commit `feat(agents): daily cleanup of untouched New agent agents`.

### Task 4: Apply a template to an existing agent (REST × MCP × CLI)

**Files:**
- Create: `app/api/agent_template_apply.py` (router prefix `/api/v1/agents`, `POST /{agent_id}/template`)
- Modify: `app/main.py` (include router), `src/audit_events.py` (`agent.template_applied`), `src/audit_posture.py`, `tests/snapshots/openapi.json`
- Modify: `app/api/mcp/foundation_tools.py` (`agent_template_apply(template_id: str, agent_id: str = "")`, in `FOUNDATION_TOOL_NAMES` and `AGENT_PROFILE_TOOL_NAMES`)
- Modify: `cli/` agent commands (`agnes agent template apply <agent> <template-id>`)
- Test: `tests/test_agent_template_apply.py` (new)

**Interfaces:**
- Consumes: `_template_prefill` (`app/api/agents_builder_shared.py:456`), `suggested_schedule(doc)` (`app/api/agent_templates.py:411`), `propose_change(...)` (`app/api/agent_settings_changes.py:1065`), `propose_schedule(...)` (`app/api/agent_schedule_proposals.py:524`), `is_placeholder_name`.
- Produces: `POST /api/v1/agents/{agent_id}/template {"template_id": str, "session_id": str | null}` → `200 {"applied": ["role","instructions","tone","greeting","name"?], "proposals": [{"kind": "settings"|"schedule", "id": str}]}`; MCP and CLI return the same shape.

- [ ] **Step 1: Write the failing tests:**
  - `test_apply_sets_content_and_name_from_placeholder`: placeholder agent + template `weekly-kpi-digest` → role/instructions/tone/greeting equal the template's; name becomes `Weekly KPI digest`; `applied` lists them.
  - `test_apply_keeps_person_name`: agent named `Loads` → name unchanged, not in `applied`.
  - `test_suggestions_become_proposals_not_changes`: template with `suggested_data` and `suggested_schedule` → agent `knowledge` unchanged, schedules empty; `proposals` holds one `settings` (knowledge) and one `schedule` proposal, both pending.
  - `test_refused_for_non_owner_and_unattended`: another user → 403; MCP call from a scheduled run or delegated session → refused with the same reason code creation uses.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement the route with `require_resource_access` on the agent (owner/manage), audit `agent.template_applied`, MCP tool and CLI command calling the same service function `apply_template(agent: dict, template_id: str, owner: dict, session_id: str | None) -> dict`.
- [ ] **Step 4:** Run the test file plus `tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py -q` → PASS; `python3 scripts/verify_syncmap.py` clean.
- [ ] **Step 5:** Commit `feat(agents): apply a template to an existing agent as proposals`.

### Task 5: Template chips in a new agent's opening message

**Files:**
- Modify: `src/agent_chat_setup/opening.py` (`seed_opening`: for a placeholder agent and with the switch on, append a `next_actions` fence of up to three items `Start from the “<title>” template` and a line `[All templates](/agents?templates=1)`)
- Modify: `app/chat/agent_profile.py` (rail: such a message means call `agent_template_apply` with that template's id)
- Test: extend `tests/test_agent_placeholder_name.py`

**Interfaces:**
- Consumes: the template list ordered by "agents made from it" (the gallery's count; `app/api/agent_templates.py`), Task 4's MCP tool.

- [ ] **Step 1:** Tests: `test_opening_offers_three_templates` (fence has three `Start from the “…” template` items, ordered by use count, only templates the owner may see) and `test_no_chips_when_switch_off`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(agents): new agent offers templates in its first message`.

### Task 6: + creates the agent at once (web)

**Files:**
- Modify: `web/src/routes/agents/index.tsx` (`startNew` ~737, `create` mutation ~752, `?templates=1` opens `NewAgentGallery`)
- Modify: `web/src/features/agents-list/api.ts` (`create(name: string, opts?: { createdVia?: 'agents_plus' })`, `applyTemplate(agentId: string, templateId: string)`)
- Modify: `web/src/features/agents-list/templateModel.ts` (`templateHref` unused when the switch is on), `NewAgentGallery.tsx`, `TemplateDetail.tsx`, `AgentsWelcome.tsx` (hide **Build it** / **Start blank** when on)
- Test: `web/src/routes/agents/index.test.tsx`, `web/src/features/agents-list/*.test.tsx`

**Interfaces:**
- Consumes: Task 2 create body, Task 4 endpoint.

- [ ] **Step 1: Failing tests:** with `agent_builder_retired` and `agent_chat_setup` on, clicking **New agent** sends `POST /api/v1/agents` with `{"name": "", "created_via": "agents_plus"}` and opens `?open=<id>` without a dialog; with `agent_chat_setup` off the dialog still opens; **Use template** creates with `agents_plus`, then calls `POST /api/v1/agents/<id>/template`, then opens the chat; **Build it** and **Start blank** are absent.
- [ ] **Step 2:** `pnpm --dir web exec vitest run src/routes/agents src/features/agents-list` → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5:** Commit `feat(web): + creates a New agent and opens its chat`.

### Task 7: Agent panel edits name, schedules and what it works with

**Files:**
- Modify: `web/src/features/agent-panel-compact/AboutCard.tsx` (Name field via `useSettingsSave(..., 'name')`; **Edit agent** → **Advanced settings** linking `settingsHref(agent)`)
- Modify: `web/src/features/agent-panel-compact/api.ts` (`SettingField` adds `'knowledge' | 'plugins'`; `saveSetting` PUTs them to `/api/v1/agents/{id}`)
- Modify: `web/src/features/agent-panel-compact/ScheduleCard.tsx`, `CompactAgentPanel.tsx` (~243) (owner sees the card with zero schedules; **+ Add schedule** and the row's **Edit…** open `ScheduleForm` inline using `useBuilderSchedules`; **Manage schedules** → Advanced settings `section=schedules`)
- Create: `web/src/features/agent-panel-compact/AddToAgentDialog.tsx` (`DialogShell size="large"`, tabs Connections · Data · Files · Skills; bodies: the `ConnectionPickerDialog` content, `KnowledgePicker` filtered to data kinds / to collections, `CapabilitiesPicker` plugins and skills)
- Modify: `web/src/features/agent-builder/IngredientPicker.tsx`, `web/src/features/chat-connections/ConnectionPickerDialog.tsx` (export their bodies as `KnowledgePickerBody`, `CapabilitiesPickerBody`, `ConnectionPickerBody` without changing the dialogs' behaviour)
- Modify: `web/src/features/agent-panel-compact/WorksWithCard.tsx` / `routes/agents/index.tsx` ~1632 (**Add** opens `AddToAgentDialog` when the switch is on)
- Test: `AboutCard.test.tsx`, `ScheduleCard.test.tsx`, `AddToAgentDialog.test.tsx` (new)

**Interfaces:**
- Consumes: `useBuilderSchedules({api, agentId, slug, enabled, link})`, `ScheduleForm` props (`features/agent-builder/ScheduleForm.tsx:47-65`), the knowledge pool from `GET /api/v1/agent-builder/page-context?open=<id>` (kept, see PR 2).
- Produces: `settingsHref(agent: Pick<AgentIndexRow,'id'>, section?: string, extra?: Record<string,string>): string` in `web/src/features/agents-list/model.ts` → `/agents/settings?open=<id>[&section=…]` when the switch is on, else today's `builderHref` form.

- [ ] **Step 1: Failing tests:** Name edit PUTs `{"name": "Loads"}` and shows Undo; **Advanced settings** href is `/agents/settings?open=<id>`; zero schedules + owner shows **+ Add schedule**, saving POSTs `/api/v1/agents/<slug>/schedules`; **Add** → Data tab → picking a package PUTs `knowledge` with the new id appended and shows Undo; a non-owner sees none of these controls.
- [ ] **Step 2:** `pnpm --dir web exec vitest run src/features/agent-panel-compact` → FAIL. **Step 3:** Implement. **Step 4:** → PASS.
- [ ] **Step 5:** Commit `feat(web): agent panel edits name, schedules and data`.

### Task 8: Advanced settings page

**Files:**
- Create: `web/pages/agents.settings.json` (`path: "/agents/settings"`, `spa: true`, `chrome: "app"`, `guard: "agent_profiles"`)
- Create: `web/src/routes/agents/settings.tsx` (`FormPage` archetype; search `open`, `section`, `schedule`, `new_schedule`)
- Create: `web/src/features/agent-settings/AgentSettingsSections.tsx` (the section stack extracted from `useAgentBuilderShell.tsx` ~570–700, rendered in one `FormBodySection`; no **More settings** fold; order from the spec §3)
- Create: `web/src/features/agent-settings/useWorkingCopyAutosave.ts` (`(api, agentId) => (field: keyof WorkingCopy, value) => Promise<void>`: PUT `/api/v1/agents/{id}` with that field, Undo toast as `useSettingsSave`)
- Modify: `web/src/features/agent-builder/useAgentBuilderShell.tsx` (render `AgentSettingsSections` so the builder and the page share one stack until PR 2)
- Modify: `app/web/spa.py` (page registration if the records need it)
- Test: `web/src/routes/agents/settings.test.tsx` (new); `archetype-guard.test.ts`, `catalogue-coverage.test.ts` must pass

**Interfaces:**
- Consumes: `GET /api/v1/agent-builder/page-context?open=<id>`; section props as listed in `features/agent-builder/*Section.tsx`; `settingsHref` (Task 7).
- Produces: route `/agents/settings?open=<id>&section=<key>`; header back link **Back to <name>’s chat** → `/agents?open=<id>`; header actions **Share**, ⋯ (**Pause/Resume**, **Duplicate**, **Save as template…**, **Delete…**); a draft agent shows the note "This agent is a draft" with **Mark ready** (PUT `status: "ready"`).

- [ ] **Step 1: Failing tests:** page renders all sections for the owner; changing Tone PUTs `{"tone": "friendly"}` and shows Undo (no Save button anywhere); `section=schedules&schedule=<sid>` opens that schedule's editor; a shared recipient sees the sections read-only; the page 404s (route gate) when the switch is off; a draft shows **Mark ready**.
- [ ] **Step 2:** `pnpm --dir web exec vitest run src/routes/agents/settings.test.tsx src/patterns` → FAIL. **Step 3:** Implement. **Step 4:** → PASS; builder tests `src/features/agent-builder` still pass.
- [ ] **Step 5:** Commit `feat(web): Advanced settings page for an agent`.

### Task 9: Every link and redirect points to the new places

**Files:**
- Modify (web): `features/chat/agentPage.ts:32` (**Advanced settings**), `features/agents-list/AgentDetail.tsx` (633, 831, 861, 942, 957, 975 → `settingsHref`), `features/share-dialog/ShareDialog.tsx:1071`, `routes/agents/index.tsx` (495, 710 → copy's chat, 1747), `features/agent-panel/PanelBody.tsx` (**Settings** → **Advanced settings**), `features/chat/answerHandoff.ts` + `AnswerFooter.tsx:120` (**Make it an agent** sends `Make me an agent that answers this for me and tells me what changed since last time: <question>` to the current chat when the switch is on), `routeGate.ts:423-433`
- Modify (server): `app/web/spa.py` `_agents_builder_redirect` (453) and `_agent_builder_redirect` (464) → `/agents/settings?…` (keep `open`, `section`, `schedule`, `new_schedule`; `new=1` → `/agents`; `template=<id>` → `/agents?templates=1`); `app/api/agent_panel.py:141` (`builder_path` → settings path); `app/api/agent_settings_fields.py:631` (copy link → `/agents?open=<id>`)
- Test: `tests/test_spa_redirects*.py` (touched), `tests/test_agent_panel_api.py`, web tests of the touched features

- [ ] **Step 1: Failing tests:** each redirect with the switch on and off (Review Focus 5); `builder_path` value per switch; web menu labels and hrefs per switch.
- [ ] **Step 2:** Run the touched files → FAIL. **Step 3:** Implement. **Step 4:** → PASS; `grep -rn "agents/build" web/src app | grep -v -E "test|agent-builder/"` shows only switch-off branches.
- [ ] **Step 5:** Commit `feat(agents): builder links lead to Advanced settings and the panel`.

### Task 10: Documentation, changelog and the local gate

**Files:**
- Modify: `app/user_docs/agents.md` (replace "Building an agent" with "Creating and setting up an agent": + and self-naming, templates as cards, the panel, Advanced settings; lines named in the spec §8), `agent-panel.md`, `creating-agents-from-chat.md`, `instruction-history.md`, `chats.md:564`, `agent-wallet.md:563`, `usage-reporting.md:61`; `GLOSSARY.md` (Agent panel entry; add **Advanced settings**); `docs/agents.md`; `docs/api-reference.md` (template apply); `src/_builtin_marketplace/plugins/agnes-analyst/skills/agnes-web-guide/references/user-pages.md` and its copy under `app/initial_workspace_default/`
- Create: `changelog.d/retire-agent-builder.md`

- [ ] **Step 1:** Write the docs; user docs describe the behaviour "where your admin turned it on" (switch on) next to today's.
- [ ] **Step 2: Local gate:** `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`; the Postgres test files touched in Tasks 2–5, 9; `pnpm --dir web check`. All green.
- [ ] **Step 3:** Commit `docs(agents): creating and setting up agents without the builder`; push; `gh pr create --draft`; watch CI with `python3 scripts/dev/pr_next_step.py <N>`.
- [ ] **Step 4: Live check (verify-agnes-app, `AGNES_VERIFY_PORT=auto`)** with both switches on: + → `New agent` opens asking its job; answer → renamed with Undo; template chip → content applied, data and schedule as cards; panel Name/schedule/Add; Advanced settings tone change with Undo; `/agents/build?open=<id>&section=schedules` lands on the page. Screenshots into the PR.

---

## PR 2: delete the builder (after the switch has run on Keboola prod)

Precondition: `agent_builder_retired` and `agent_chat_setup` on at Keboola dev and prod, no open regressions; ask Zdeněk before turning it on at other instances.

### Task 11: Move what others import out of the builder modules

**Files:**
- Create: `app/api/agent_patch.py` (move `PATCHABLE` and `_sanitize_patch` from `app/api/agent_builder.py`; public name `sanitize_agent_patch`)
- Modify: `app/api/agent_settings_changes.py:15` and any other importer
- Move: section components and hooks still used by the Advanced settings page from `web/src/features/agent-builder/` to `web/src/features/agent-settings/` (keep `IngredientPicker`, `ScheduleForm`, `useBuilderSchedules` and each `*Section.tsx` the page renders)

- [ ] **Step 1:** Move; run `.venv/bin/pytest tests/test_agent_settings_changes*.py -q` and `pnpm --dir web exec vitest run src/features/agent-settings src/features/agent-panel-compact` → PASS.
- [ ] **Step 2:** Commit `refactor(agents): agent patch rules and settings sections leave the builder`.

### Task 12: Delete the builder and the switch

**Delete:** `web/src/routes/agents/build.tsx` (keep `web/pages/agents.build.json` as a redirect to `/agents/settings`), the rest of `web/src/features/agent-builder/` (shell, conversation, preview, attachments, engine), `NewAgentDialog` only if `agent_chat_setup` is on at every instance (else keep it as the fallback), **Build it** / **Start blank**; `app/api/agent_builder.py` (routes `/api/agents/{id}/builder/turn`, `/builder/engine-reply`), the builder chat profile `AGENT_BUILDER_SLUG` (`app/chat/profiles.py:1200`, `RESUMABLE_PROFILES`, `app/chat/profile_context.py:175`), MCP `agent_builder_propose` (`foundation_tools.py:14400`, lists at 1644 and 2275, `app/chat/runner.py:326`, `app/chat/approval_plain.py:342`, `src/mcp_tooling.py:1305`), `tests/test_agent_builder_{turns,engine,propose_mcp,attachments}.py`, the switch-off branches added in PR 1 and the switch itself (registry, getter, bootstrap, admin fields, SWEEP, feature-flags row).
**Keep:** `GET /api/v1/agent-builder/page-context` (the Advanced settings page reads it), audit catalog keys `agent.builder_turn` and `agent.builder.proposal_decided` (never renamed; mark them retired in the posture file), `builder_core.py`, `BuilderShell`.
**Update:** `tests/snapshots/openapi.json`, `test_documentation_api_triple_surface.py`, `db_pg/test_endpoints_smoke.py:7478`, `clients/macos/parity.json` (`agents.builder` → settings), `docs/c4/MODEL.md` (1177, 1202), the user docs' "where your admin turned it on" wording, a changelog fragment.

- [ ] **Step 1:** Delete and update; `grep -rn -E "agent_builder_propose|agents/build|agent-builder/" app src web/src cli` shows only the kept page-context endpoint and the redirect record.
- [ ] **Step 2:** Local gate as Task 10 Step 2 → green.
- [ ] **Step 3:** Commit `feat(agents): remove the agent builder`; push; draft PR; CI; live check that `/agents/build?open=<id>` redirects and every panel/settings path works.
