# People section on `rnd`: search and cards, Job Description, agents in the structure, Help Records, corrections and orphans — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task, or `/agnes-build` to run the tasks in parallel worktrees. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Everyone signed in can find a colleague by name, title, unit or responsibility, open their card (unit, manager, reports, Job Description, the agents they run, how many people they helped), browse the units as a list or a tree of people and agents, and report a wrong manager or unit; every agent sits under one accountable person with a backup, an optional parent agent and an optional unit; an agent records whom it helped and the helped person confirms it from the Inbox; admins apply correction reports and transfer orphaned agents. All behind the rollout switch `people`, Postgres only, REST × CLI × MCP.

**Architecture:** The Directory (`user_org_attributes`, `org_sources`, `src/directory/resolve.py`) stays the one model of where people sit. A new package `src/people/` holds the derivations (search, cards, an agent's place and escalation, the trust words); three new tables (`job_descriptions`, `help_records`, `directory_corrections`), two new columns on `agents` (`parent_agent_id`, `unit_path`) and one new column on `agent_contacts` (`is_backup`) come in one Alembic revision, `0516_people_section`. Routes extend the two Directory routers' pattern (`app/api/people.py`, `app/api/help_records.py`, `app/api/admin_people.py`); an agent's place set from chat is a **Settings Change** (`app/api/agent_settings_changes.py`); set from the agent panel it goes through `PUT /api/v1/agents/{id}` with Undo in a toast (coordinator contract of 7 Nov: the Settings Change route takes only a chat session), both paths through the same `validated_place` / `apply_place`, never through the frozen `agents` repository pair. The web adds `/people`, `/people/$id`, `/people/units`, `/admin/directory`, an Inbox panel for Help Records and an exported `PlaceSection` component that the agent panel's owner mounts later.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Alembic, Typer, the MCP foundation tool decorator, React + TanStack Router/Query with the `web/src/patterns` archetypes, pytest `pg_engine` + `build_seeded_client`, vitest.

**Spec:** `docs/superpowers/specs/2026-11-06-organizational-structure-research-and-plan.md` (§0, §2, §2.1, §3.1–§3.9, §4, §5) and the UI list "What changed in the prototype (v2)" in `docs/superpowers/specs/2026-11-07-people-ui-prototype-reviews.md`. Out of this plan (PR A): hiring agents, the Knowledge Graph, the person card popover in pickers, the app rail entry (below). Built by the two sibling plans and merged after this one: directory sync from identity providers (`directory_sync`, [`2026-11-07-directory-sync-rnd.md`](2026-11-07-directory-sync-rnd.md)); the agent-led unit as a record of its own and Capabilities ([`2026-11-07-agent-led-units-and-capabilities-rnd.md`](2026-11-07-agent-led-units-and-capabilities-rnd.md)). Spec §4.1 (7 Nov, delegated): Help Records are gated by the `capabilities` switch, which requires `people`; this plan's Task 9 adds the switch and re-gates Task 4's routes and tools.

## Completion checklist (7 Nov 2026, delegated; an item is done when merged into `rnd` and seen on the R&D instance)

PR A, this plan, branch `claude/people-section-rnd`:
- [x] T1 switch `people`, migration `0516_people_section`, models, repositories, `src/people/` (merged `38f6662e51`)
- [x] T2 people search, units, person cards, Job Description: REST × CLI × MCP, audit posture, `docs/api-reference.md` rows (merged `352f0c740e`)
- [x] T3 agent's place through Settings Changes, `accountability` on agent read models (merged `dc7c33ee4e`)
- [x] T4 Help Records: REST × CLI × MCP, notifications, rate limits (merged `1df05023cf`)
- [x] T5 correction reports, orphaned agents, admin-queue items, `422 directory_source_reserved` (merged `a9027c9b2b`)
- [x] T6 web `/people`, `/people/{id}`, `/people/units` (merged `bfd0471089`)
- [x] T7 web `PlaceSection` (panel edits through `PUT /api/v1/agents/{id}` with Undo), Help Record Inbox card (merged `55b51e03cb`)
- [x] T8 web `/admin/directory` (merged `95956872cb`)
- [x] T9a (merged `7c1871d724`) switch `capabilities` (requires `people`), `capabilities_enabled()`, `409 capabilities_disabled`, Help Records re-gated, `capabilities.help_counts` key, `people.hidden_groups` key; `docs/feature-flags.md`, server-config layout; transferring an agent detaches the agents under it (`parent_agent_id` cleared, named in the transfer response) so a parent never belongs to another owner
- [x] T9b user docs `app/user_docs/people.md` final (switch wording, admin keys), changelog fragment final, `GLOSSARY.md` (People, Job Description, Responsibility, Correction Report, Help Record, Accountable person, Backup; **Capability**, **Agent-led Unit** written as built in PR C)
- [x] T9c C4: the Directory and People components, the three tables and the agent columns in the DSL, regenerated (merged; `agent_units` is modelled by PR C)
- [x] T9d merged `origin/rnd` at `bfa0941fea` (head `0515_computers`, so `0516_people_section` stands), `uv sync --frozen …`, snapshot and `schema.d.ts` regenerated (`139cc47648`)
- [x] T9e whole-branch verification: guard tests 595 passed (one pre-existing red, the `agent_schedule_result_posts` row), smoke lane 878 passed, `verify_syncmap` 0 blocking, web check green but for two pre-existing vitest reds; `/agnes-review` (rules, rbac, parity, ui) findings fixed in `b8a9c307ce` and `02f8c6f780`
- [x] T9f PR into `rnd` opened ready and merged by the build (the merge of that PR is what completes this line), PR #6744 closed with a link, coordinator told
- [ ] R&D instance: `directory` and `people` on, `/people`, a person's card with their agents, a Unit change through a Settings Change with Undo, a Help Record confirmed from the Inbox

PR B, `claude/rnd-directory-sync` (plan `2026-11-07-directory-sync-rnd.md`):
- [x] switch `directory_sync`; manager, title and unit read from Entra (Graph), Okta and Google (Admin SDK) through the Group Source credentials the instance already holds, into `org_sources` / `user_org_attributes` with source `sync:<provider>` and precedence admin > import > sync
- [x] admin page and API show the last sync, its counts and the missing scope; CLI and MCP parity; audit posture; user docs on `admin-directory.md`; changelog; feature-flags; C4
- [ ] merged (#6851, `bd7bce9e88`, migration `0520_directory_sync`); R&D instance: a sync run reported on Admin → Directory

PR C, `claude/rnd-agent-led-units-capabilities` (plan `2026-11-07-agent-led-units-and-capabilities-rnd.md`):
- [x] agent-led unit: `agent_units`, Settings Change `leads_unit`, in the unit tree and on `/people/units`, an Agent-led badge instead of a dashed outline (rozhodnuto 7. 11., Zdeněk delegoval: the badge reads in both themes and on the list, the outline did not), lead agent and accountable person, parent-unit agent counts
- [x] Capabilities: model, declared capability with holder confirmation, receiver confirmation on Help Records and the automatic evidence kinds, confirmed vs declared on the person's page, "who can help with…" search ranking confirmed above declared, CLI and MCP tools, user docs, changelog, glossary, C4
- [x] smoke rows for People, Job Descriptions, Help Records, Capabilities, the admin queues and Directory sync on both backends (`tests/db_pg/test_endpoints_smoke.py`, PR D)
- [ ] merged (#6845, `ed9bdfbeab`, migration `0518_agent_units_capabilities`); R&D instance: a capability declared and confirmed, found by "who can help with…"

## Global Constraints

- CLAUDE.md rules, all of them; the ones this build leans on: no comments in code (rule 2); one `changelog.d/people-section.md` fragment, written by the integrator in Task 9, never `CHANGELOG.md` (rule 3); Postgres-only repositories `src/repositories/<name>_pg.py`, registered PG-only in `src/repositories/__init__.py` `_REGISTRY` with a `*_repo()` factory and an `__all__` entry, reached only through the factory (rule 4, `.claude/rules/app-state.md`); every route has an authorization dependency and an audit posture (rule 7, `.claude/rules/api-auth-audit.md`, the six places in `.claude/skills/agnes-conventions/references/audit.md`); REST × CLI × MCP × docs change together (rule 8); glossary words (rule 17); the rollout switch decided before code (rule 19). No new environment variable (rule 5).
- The switch: `Switch(name="people", purpose="rollout", issue=6806, introduced="2026-11-07", config_keys=("features", "people"), env_var="", kind="bool", default=False, effect="live", category="product", editable=True, description=…)`. `people_enabled()` is true only when `switch_value("people")` **and** `directory_enabled()` are true. While it is false: every new route answers `409 people_disabled` (`{"error": "people_disabled", "message": "the People section is switched off on this instance"}`), every new MCP tool is hidden, the new fields of existing responses are absent or empty, and a Settings Change carrying a place key answers `409 people_disabled`.
- One Alembic revision for the whole build: `migrations/versions/0516_people_section.py`, `revision = "0516_people_section"`, `down_revision = "0515_computers"` (today's `migrations/HEAD` of `origin/rnd`), the empty marker `migrations/shipped/0516_people_section`, and `migrations/HEAD` rewritten to `0516_people_section`. Of the two builds merging into `rnd` now, the second to merge renumbers with `python3 scripts/dev/renumber_migration.py --base origin/rnd --merge`; never edit an id by hand.
- Models live in `src/models/people.py` (new) and in the existing `src/models/agents.py` / `src/models/agent_questions.py`, imported in `src/models/__init__.py` so `src/db_pg.py` `Base.metadata` sees them.
- The `agents` repository is a frozen DuckDB↔Postgres pair: do **not** add the new columns to `_UPDATABLE` in `src/repositories/agents.py` / `agents_pg.py` and add no method to that pair. Everything that reads or writes `agents.parent_agent_id` / `agents.unit_path` goes through the new PG-only `agent_place_repo()`; the backup flag goes through new methods on the PG-only `agent_questions_repo()` (it owns `agent_contacts`).
- Accounts: a "person" is a `users` row with `kind` human (`src.service_accounts.is_person`) and `deactivated_at IS NULL`. Emails are compared through `src.user_identity.normalize_email`.
- Text matching (search, unit filter) is case- and accent-blind: `src/people/text.py::fold(s)`: `unicodedata.normalize("NFKD", s)`, drop the combining marks, then `casefold()`; a query matches when every whitespace-separated folded term is a substring of the folded haystack (the same rule as the web's `matchesAllTerms`).
- Unit paths travel as `list[str]` in JSON and as one string joined by `" / "` in query parameters and URLs (the separator `/api/directory/unit` already accepts).
- Error codes, used by every surface: `409 people_disabled`; `404 directory_person_not_found` (exists); `403 person_credential_required` (exists, `app/auth/agent_management.py::PERSON_CREDENTIAL_REQUIRED`); `400 agent_parent_invalid` with `reason` in `parent_not_found|parent_other_owner|parent_self|parent_cycle`; `400 agent_unit_follows_parent`; `400 agent_unit_unknown`; `400 agent_backup_invalid` with `reason` in `backup_not_found|backup_not_person|backup_inactive|backup_is_owner`; `403 help_agent_required`; `409 help_self`; `429 help_rate_limited` with `scope` in `hour|session`; `404 help_record_not_found`; `403 help_decide_forbidden`; `409 help_record_decided`; `429 correction_rate_limited`; `404 directory_correction_not_found`; `409 directory_correction_decided`; `409 correction_not_applicable` (field `other`, or a `manager` value that is not an email).
- Tests are the exception (rule 13): basic coverage only, in **one** new file `tests/db_pg/test_people_api_pg.py` (Tasks 2–5 each append one class, using `build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)` from `tests/db_pg/_parity_sweep_util.py` and the switch-writing helper shape of `tests/db_pg/test_directory_api_pg.py`), and at most one vitest file, `web/src/features/people/model.test.ts`. Registry, parity and posture lists that existing guard tests read are data, not new tests. Everything else is verified by running it.
- Local verification is the gate (CI on PRs into `rnd` runs lean checks and the build only, no pytest): the named test file, `python3 scripts/verify_syncmap.py`, the smoke lane `.venv/bin/pytest tests/ connectors/ --lane smoke -n 4 -q`, `pnpm --dir web check` for web tasks, and the running app with the `verify-agnes-app` skill where a builder can. Known red on `rnd` and not ours: `test_changelog_integrity` (an existing fragment), `test_test_value_ratchet`, `test_api_response_typing_ratchet`, `test_documentation_api_triple_surface` (the `/computers` routes). Until Task 9 regenerates it, the OpenAPI snapshot test is expected red in Tasks 2–5; builders may run `make update-openapi-snapshot` to look but commit neither `tests/snapshots/openapi.json` nor `web/src/api/schema.d.ts`.
- After pulling `rnd`: `uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis` (the Copilot SDK dependency). Branches are `claude/…`, never `zs/…`; the PR targets `rnd`.
- Merge magnets are edited **additively**: each task appends its own block and never reorders or reformats other lines. The magnets: `app/switches.py`, `app/api/admin.py` (flag hints), `app/api/server_config_layout.py`, `docs/feature-flags.md`, `src/models/__init__.py`, `src/repositories/__init__.py`, `migrations/HEAD`, `src/audit_posture.py`, `src/audit_events.py`, `src/mcp_tooling.py` (tool titles), `app/api/mcp/foundation_tools.py` (tool bodies, `FOUNDATION_TOOL_NAMES`, `_FEATURE_GATED_TOOL_GROUPS`), `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py` (`_COHORT`, `_EXEMPT`), `tests/db_pg/test_get_status_parity_sweep.py` and `tests/db_pg/test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`), `cli/main.py`, `app/main.py` (router registration), `app/notifications.py` (`_REASONS`, `NEEDS_YOU_KINDS`), `src/repositories/admin_queue_items_pg.py` (`_QUEUES`), `app/web/admin_signals.py`, `app/services/admin_queue_notify.py`, `web/src/features/notifications/kinds.ts`, `app/web/spa.py` (`GUARDS`), `docs/api-reference.md`, `tests/db_pg/test_people_api_pg.py`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, `GLOSSARY.md`, `changelog.d/`. `docs/c4/` is not touched.
- Not ours, do not touch: the app rail (`web/src/chrome/AppRail.tsx`, `web/src/chrome/railActive.ts`, `app/web/rail_model.py`, `app/web/nav_availability.py`): another session is rebuilding them and adds the People entry behind the `people` switch itself; in this build `/people*` is reachable by direct link. The agent panel (`web/src/features/agents-list/**`): another session owns it; this build exports `web/src/features/people/PlaceSection.tsx` and touches no agents-list file. `agents.created_via` and the Chief of Staff's agent creation: an agent created by any path appears under its owner with no extra field.

## Response shapes (the contract between backend and web tasks)

Every shape below is a Pydantic model with exactly these field names. Web tasks type them by hand in `web/src/features/people/model.ts` from this section (as `web/src/features/computers/model.ts` does) and switch to `schema.d.ts` once Task 9 regenerates it.

```text
PersonRef            { email: str, user_id: str | null, name: str | null }
AgentRef             { id: str, name: str }
Responsibility       { text: str (1..120, stripped), note: str | null (<=200), cadence: str | null (<=40) }
EscalationStep       { role: "owner" | "backup" | "manager", person: PersonRef }
AlsoOwnsItem         { kind: "metric" | "decision_domain" | "curated_domain", id: str, name: str, href: str | null }

PeopleSearchRow {
  kind: "person" | "agent"
  key: str                         # person: normalized email; agent: agent id
  name: str | null
  email: str | null                # person rows only
  user_id: str | null              # person: account id or null; agent: null
  in_directory: bool               # agent rows: true when its effective unit came from the directory
  title: str | null                # person rows
  unit: str | null
  unit_path: list[str] | null      # agent rows: the effective unit (own, parent's, else owner's)
  manager: PersonRef | null        # person rows: whom they report to
  accountable: PersonRef | null    # agent rows: the owner
  under: AgentRef | null           # agent rows: the parent agent
  responsibilities: list[Responsibility]   # person rows; [] for agents
  matched_responsibility: int | null       # index into responsibilities of the line the query matched
  agent_count: int                 # person rows: ready agents they own that the caller may run or owns
  agent: PeopleAgentFacts | null   # agent rows
}
PeopleAgentFacts     { description: str | null, role: str | null, status: "draft" | "ready", trust: str | null, needs: "you" | "owner" | null }
PeopleSearchResponse { items: list[PeopleSearchRow], total: int, limit: int, offset: int,
                       directory_empty: bool,          # no org_sources row at all
                       view_unavailable: "not_in_directory" | null }   # view=my_unit for a caller the directory does not know

UnitNode             { name: str, unit_path: list[str], member_count: int, agent_count: int, children: list[UnitNode] }
UnitTree             { units: list[UnitNode] }          # GET /api/directory/units

PersonAgent {
  id: str, name: str, description: str | null, role: str | null,
  status: "draft" | "ready", trust: str | null,
  under: str | null,               # parent agent id
  unit_path: list[str] | null,     # effective unit
  shared_group_count: int, mine: bool,
  needs: "you" | "owner" | null    # "you" for the caller's own agent that needs them, "owner" on someone else's
}
DirectoryPerson (existing GET /api/directory/person, new fields; all empty/null while `people` is off) {
  …existing fields (email, user_id, name, in_directory, unit, unit_path, manager_email, title, source, updated_at, manager, reports)…
  job_description: str | null                      # Markdown
  job_description_updated_at: datetime | null
  responsibilities: list[Responsibility]
  agents: list[PersonAgent]                         # agents the caller may run or owns; drafts only to the owner
  private_agent_count: int                          # this person's ready agents the caller cannot see
  helped_count: int | null                          # distinct people with a confirmed Help Record in 90 days; null when hidden or off
  backup: PersonRef | null                          # the backup of most of their agents
  escalation: list[EscalationStep]                  # for their agents: backup, then their manager
  also_owns: list[AlsoOwnsItem]
  ask_agent: AgentRef | null                        # a ready agent of theirs the caller may run through a group grant
  is_self: bool
}

JobDescriptionIn     { text: str (<=20000), responsibilities: list[Responsibility] (<=20), help_counts_hidden: bool = false }
JobDescriptionOut    { user_id: str, text: str, responsibilities: list[Responsibility], help_counts_hidden: bool, updated_at: datetime | null }

AgentAccountability (GET /api/v1/agents/{agent_id} key `accountability`, AgentIndexRow field `accountability`; absent while `people` is off) {
  owner: PersonRef
  backup: PersonRef | null
  parent: AgentRef | null
  unit_path: list[str] | null
  unit_source: "agent" | "parent" | "owner" | null
  escalation: list[EscalationStep]                  # owner, then backup, then the owner's manager; missing steps left out
  children: list[AgentRef]                          # agents with this parent the caller may see
  trust: str | null
}

HelpRecordIn         { what: str (1..120, stripped), ref: str | null (<=500), run_id: str | null (<=64) }
HelpRecordOut        { id: str, helper: PersonRef, helped: PersonRef, agent: AgentRef, what: str, ref: str | null,
                       state: "recorded" | "confirmed" | "declined" | "hidden",
                       recorded_at: datetime, decided_at: datetime | null, session_id: str | null, run_id: str | null,
                       you_are: "helper" | "helped" }
HelpRecordList       { items: list[HelpRecordOut], total: int }
HelpRecordDecision   { decision: "confirm" | "decline" | "hide" }

CorrectionIn         { about_email: str (<=320), field: "manager" | "unit" | "title" | "other", proposed: str (1..200), note: str | null (<=500) }
CorrectionOut        { id: str, reporter: PersonRef, about: PersonRef, field: str, current: str | null, current_source: str | null,
                       proposed: str, note: str | null, state: "open" | "applied" | "declined",
                       decided_by: PersonRef | null, decided_at: datetime | null, created_at: datetime }
CorrectionList       { items: list[CorrectionOut], open_count: int }
CorrectionDecision   { decision: "apply" | "decline" }

OrphanCandidate      { role: "backup" | "manager", person: PersonRef }
OrphanAgent          { agent: AgentRef, status: "draft" | "ready", owner: PersonRef, owner_deactivated_at: datetime, candidates: list[OrphanCandidate] }
OrphanList           { items: list[OrphanAgent] }
```

Routes (all new ones gated by `require_people`):

| Route | Auth | Body → Response | Audit action |
|---|---|---|---|
| `GET /api/directory/people?q&view=everyone\|my_unit\|leads&unit&include_agents&limit(1..200, 50)&offset` | `get_current_user` | → `PeopleSearchResponse` | `directory.people_read` |
| `GET /api/directory/units` | `get_current_user` | → `UnitTree` | `directory.units_read` |
| `GET /api/directory/person` (exists) | `get_current_user` | → `DirectoryPerson` | `directory.person_read` (exists) |
| `GET /api/directory/me/job-description` | `get_current_user` | → `JobDescriptionOut` | `directory.job_description_read` |
| `PUT /api/directory/me/job-description` | `require_person_credential` | `JobDescriptionIn` → `JobDescriptionOut` | `directory.job_description_update` |
| `POST /api/directory/corrections` | `require_person_credential` | `CorrectionIn` → `CorrectionOut` (201) | `directory.correction_report` |
| `GET /api/admin/directory/corrections?state=open\|all` | `require_admin` | → `CorrectionList` | `directory.corrections_read` |
| `POST /api/admin/directory/corrections/{correction_id}/decide` | `require_admin` | `CorrectionDecision` → `CorrectionOut` | `directory.correction_decide` |
| `GET /api/admin/directory/orphans` | `require_admin` | → `OrphanList` | `directory.orphans_read` |
| `POST /api/v1/help-records` | `get_current_user` (agent session checked in the handler) | `HelpRecordIn` → `HelpRecordOut` (201) | `help_record.record` |
| `GET /api/v1/help-records?as=all\|helper\|helped&state&limit&offset` | `get_current_user` | → `HelpRecordList` | `help_record.list_read` |
| `POST /api/v1/help-records/{record_id}/decide` | `require_person_credential` | `HelpRecordDecision` → `HelpRecordOut` | `help_record.decide` |
| `POST /api/v1/agent-settings-changes` (exists) | exists | patch gains `parent_agent_id`, `unit_path`, `backup_user_id` | `agent.settings_change.apply` (exists) |
| `GET /api/v1/agents/{agent_id}`, `GET /api/v1/agents/index` (exist) | exist | + `accountability` | exist |

## Review Focus

- `GET /api/directory/person` and `GET /api/directory/people` never list another person's draft agents or private agents by name (only `private_agent_count`), and a Help Record's `what`/`ref` is returned only to its helper and helped person; admins see counts only. Test: Task 2, Task 4.
- An agent's place is validated in `plan_patch` before a proposal or an apply exists: a parent owned by someone else, the agent itself, a cycle of any length, a unit on an agent that has a parent, a backup who is deactivated, a service account or the owner: each refused with its code, nothing recorded. Undo of an applied place change restores the parent, the unit and the backup flag exactly. Test: Task 3.
- `POST /api/v1/help-records` from a person's own credential, or from an agent session the agent's owner drives (helper = helped), never writes a row (`403 help_agent_required` / `409 help_self`), and the 21st record in an hour or the 4th in a session is refused before insert. Test: Task 4.
- Applying a correction writes a source-`admin` row for that one person, and a later re-import of source `hr` does not overwrite it nor delete it, while every other `hr` row is still replaced. Test: Task 5.
- With `people` off, each new route answers `409 people_disabled`, the new MCP tools are absent from `tools/list`, and `GET /api/directory/person` answers exactly what it answers today. Test: Task 2 (one parametrized check over the new GET routes).

---

### Task 1: The switch, the schema and the shared readers

**Files:**
- Modify: `app/switches.py` (a `people` block right after the `directory` switch, line ~2920), `app/api/admin.py` (flag hint next to `"directory"`, line ~8927), `app/api/server_config_layout.py` (entry next to `"features.directory"`, line ~3433), `docs/feature-flags.md` (a row after `directory`, line ~398)
- Create: `src/models/people.py`; modify `src/models/agents.py` (`Agent`), `src/models/agent_questions.py` (`AgentContact`), `src/models/__init__.py`
- Create: `migrations/versions/0516_people_section.py`, `migrations/shipped/0516_people_section` (empty); modify `migrations/HEAD`
- Create: `src/people/__init__.py` (empty), `src/people/switch.py`, `src/people/text.py`, `src/people/trust.py`, `src/people/place.py`, `app/api/people_gate.py`
- Create: `src/repositories/job_descriptions_pg.py`, `src/repositories/help_records_pg.py`, `src/repositories/directory_corrections_pg.py`, `src/repositories/agent_place_pg.py`; modify `src/repositories/__init__.py`, `src/repositories/directory_pg.py`, `src/repositories/agent_questions_pg.py`
- Modify: `app/auth/agent_management.py` (one public dependency)
- Modify: `app/api/mcp/foundation_tools.py` (one line in `_FEATURE_GATED_TOOL_GROUPS` only)

**Interfaces (produced, consumed by Tasks 2–8):**
- `src/people/switch.py`: `def people_enabled() -> bool`.
- `app/api/people_gate.py`: `def require_people() -> None` (raises `RequiresPostgresBackend("people")` when `not use_pg()`, then `HTTPException(409, {"error": "people_disabled", "message": …})` when `not people_enabled()`; same shape as `app/api/directory.py::require_directory`).
- `app/auth/agent_management.py`: `def require_person_credential(request: Request, user: dict = Depends(get_current_user)) -> dict: return _person_agent_credential(request, user)` (always enforced, not gated by `agent_chat_setup`; this is the `person_credential_required` rule `agent_create` uses).
- `src/people/text.py`: `fold(value: str | None) -> str`, `terms(q: str) -> list[str]`, `matches_all(haystack: str, wanted: list[str]) -> bool`, `PATH_JOIN = " / "`, `split_path(value: str) -> list[str]`.
- `src/people/trust.py`: `trust_words(check_before: str | None, run_review: str | None) -> str | None`. `check_before` (from `src.agent_chat_setup.check_before.check_before_of(agent["system_prompt"])`) maps `writes` → "asks before writes", `outside` → "asks before anything leaves Agnes", `deletes` → "asks before deleting or spending", `every_step` → "shows its plan before every step"; `run_review` `always` adds "answers reviewed", `background` adds "unattended answers reviewed"; parts joined by " · "; both absent or `off` → `None`. No other lifecycle field is read or invented.
- `src/people/place.py` (pure derivation over repository reads; no FastAPI):
  - `effective_unit(agent_id, places: dict[str, dict], owner_units: dict[str, list[str] | None]) -> tuple[list[str] | None, str | None]` → (path, `"agent"|"parent"|"owner"|None`): the agent's own `unit_path`, else walk `parent_agent_id` up (bounded by the number of agents) to the first with a `unit_path`, else the top agent's owner's directory `unit_path`.
  - `accountability_for(agents: list[dict], caller_id: str) -> dict[str, dict]` builds `AgentAccountability` dicts for many agents with a fixed number of queries: `agent_place_repo().places(ids)`, `agent_place_repo().children_of(ids)`, `agent_questions_repo().backups_for(ids)`, `resolve.attributes_for_users(owners)`, `users_repo().get_info_by_ids(...)`; `children` filtered to agents the caller may see (`visible_agent_ids`).
  - `escalation(owner: PersonRef, backup: PersonRef | None, manager: PersonRef | None) -> list[EscalationStep]` in that order, skipping `None` and a manager equal to the owner.
  - `visible_agent_ids(user_id: str) -> set[str]`: the caller's own agents (`agents_repo().list_for_user`) plus the ids `app.api.agents_builder_shared._granted_agent_ids` returns for them (the same set `app/api/agents_admin.py::_owned_and_granted_rows` uses; never re-implement grant resolution), minus `is_default` agents.
  - `validated_place(agent: dict, requested: dict, owner_id: str) -> dict` used by Task 3 (see there) lives here so Task 5's orphan view and Task 2's cards share the rules.
- Repositories (PG-only, factories `job_descriptions_repo()`, `help_records_repo()`, `directory_corrections_repo()`, `agent_place_repo()`):
  - `JobDescriptionsPgRepository`: `get(user_id) -> dict | None`, `get_many(user_ids) -> dict[str, dict]`, `all_rows() -> dict[str, dict]` (for search), `upsert(user_id, *, text, responsibilities, help_counts_hidden) -> dict`.
  - `HelpRecordsPgRepository`: in Task 1 only `helped_counts(helper_ids: list[str], since: datetime) -> dict[str, int]` (`count(DISTINCT helped_user_id) WHERE state='confirmed' AND recorded_at >= since`); Task 4 adds the rest.
  - `DirectoryCorrectionsPgRepository`: constructor only; Task 5 adds methods.
  - `AgentPlacePgRepository`: `places(agent_ids) -> dict[str, {"parent_agent_id", "unit_path"}]`, `children_of(agent_ids) -> dict[str, list[{"id","name","owner_user_id","status"}]]` (excluding `deleted_at`), `set_place(agent_id, *, parent_agent_id: str | None, unit_path: list[str] | None) -> None` (one `UPDATE agents SET parent_agent_id = :p, unit_path = CAST(:u AS jsonb), updated_at = now()`), `ancestors(agent_id) -> list[str]` (recursive CTE over `parent_agent_id`, cycle-safe with a depth cap of 64); `orphans()` is added by Task 5, not here.
  - `AgentQuestionsPgRepository` gains `backups_for(agent_ids) -> dict[str, {"user_id","email","name"}]` (`WHERE is_backup`) and `set_backup(agent_id: str, user_id: str | None, *, added_by_user_id: str, now: datetime) -> None`: in one transaction, `UPDATE agent_contacts SET is_backup = false WHERE agent_id = :a AND is_backup`; when `user_id` is set, `INSERT … (agent_id, user_id, added_by_user_id, added_at, is_backup) VALUES (…, true) ON CONFLICT (agent_id, user_id) DO UPDATE SET is_backup = true`. At most one backup per agent is enforced here, not by a constraint (the primary key `(agent_id, user_id)` stays as it is). `list_contacts` also returns `is_backup`.
  - `DirectoryPgRepository` gains `unit_paths() -> list[list[str]]` (`SELECT DISTINCT unit_path FROM user_org_attributes WHERE unit_path IS NOT NULL`), `unit_path_exists(path: list[str]) -> bool` (some stored path starts with `path`; computed in Python over `unit_paths()`), `managers() -> set[str]` (`SELECT DISTINCT manager_email … WHERE manager_email IS NOT NULL`), and `upsert_admin(email: str, *, unit, unit_path, manager_email, title, imported_by: str | None) -> dict`: in one transaction ensure the `org_sources` row `admin` exists (insert with `generated_at = now()`, counts recomputed from `user_org_attributes WHERE source='admin'` after the write), then `INSERT … ON CONFLICT (email) DO UPDATE SET source='admin', unit=…, unit_path=…, manager_email=…, title=…, updated_at=now()`. `replace_source` changes in two places so source `admin` wins over an import: its `ON CONFLICT (email) DO UPDATE` gains `WHERE user_org_attributes.source <> 'admin'`, and it refuses `source == "admin"` (`ValueError`, which `app/api/admin_directory.py::replace_directory_source` turns into `422 directory_source_reserved`).

- [ ] **Step 1: The switch and its three listings**

Add the `Switch` from Global Constraints. Description in the neighbours' style: the People section (`/people`, a person's card, units as a list or a tree, `/admin/directory`); `GET /api/directory/people|units`, Job Descriptions (`/api/directory/me/job-description`, `agnes directory job-description`, MCP `directory_job_description_set`), an agent's place (parent agent, unit, backup) through Settings Changes, Help Records (`/api/v1/help-records`, `agnes help-records`, MCP `record_help`), correction reports and orphaned agents for admins; needs `directory` on; off: the routes answer `409 people_disabled`, the MCP tools are hidden, stored rows stay; Postgres only; read on every request. Copy the `directory` entries in `app/api/admin.py` and `app/api/server_config_layout.py` (label "People section", same group and tier as `directory`) and add the `docs/feature-flags.md` row.

- [ ] **Step 2: Models**

`src/models/people.py`: `JobDescription` (`job_descriptions`: `user_id` String PK FK `users.id` ON DELETE CASCADE, `text` Text NOT NULL default `''`, `responsibilities` JSONB NOT NULL default `'[]'`, `help_counts_hidden` Boolean NOT NULL default false, `updated_at` timestamptz NOT NULL default now()); `HelpRecord` (`help_records`: `id` String PK, `helper_user_id` FK users CASCADE NOT NULL, `helped_user_id` FK users CASCADE NOT NULL, `agent_id` FK agents CASCADE NOT NULL, `session_id` String NULL, `run_id` String NULL, `what` String(120) NOT NULL, `ref` String(500) NULL, `state` String NOT NULL default `'recorded'` with `CheckConstraint("state IN ('recorded','confirmed','declined','hidden')", name="ck_help_records_state")`, `recorded_at` timestamptz NOT NULL default now(), `decided_at` timestamptz NULL; indexes `ix_help_records_helped_recorded (helped_user_id, recorded_at)`, `ix_help_records_helper_state (helper_user_id, state, recorded_at)`, `ix_help_records_session (session_id)`); `DirectoryCorrection` (`directory_corrections`: `id` String PK, `reporter_user_id` FK users CASCADE NOT NULL, `about_email` String NOT NULL, `field` String NOT NULL with `ck_directory_corrections_field` over `manager|unit|title|other`, `proposed` String(200) NOT NULL, `note` String(500) NULL, `state` String NOT NULL default `'open'` with `ck_directory_corrections_state` over `open|applied|declined`, `decided_by` String NULL, `decided_at` timestamptz NULL, `created_at` timestamptz NOT NULL default now(); indexes `(state, created_at)`, `(reporter_user_id, created_at)`). `Agent` gains `parent_agent_id: Mapped[str | None]` (FK `agents.id` ON DELETE SET NULL, index `ix_agents_parent_agent_id`) and `unit_path: Mapped[list[str] | None]` (JSONB). `AgentContact` gains `is_backup: Mapped[bool]` (server default false, NOT NULL). Import the three new classes in `src/models/__init__.py`.

- [ ] **Step 3: The revision**

Header shape of `0515_computers.py`. `upgrade()`: the three `CREATE TABLE`s with their indexes and checks as `op.execute` DDL; `ALTER TABLE agents ADD COLUMN parent_agent_id text REFERENCES agents(id) ON DELETE SET NULL, ADD COLUMN unit_path jsonb`; `CREATE INDEX ix_agents_parent_agent_id ON agents (parent_agent_id)`; `ALTER TABLE agent_contacts ADD COLUMN is_backup boolean NOT NULL DEFAULT false`. `downgrade()` is the exact inverse in reverse order. Create the empty `migrations/shipped/0516_people_section` and write `0516_people_section` into `migrations/HEAD`.

- [ ] **Step 4: Shared readers, gate, credential dependency, registry**

Write the modules listed under Interfaces. Register the four repositories in `_REGISTRY` with the `PG` backend alone, add the factories and `__all__` names (one appended block). Add to `_FEATURE_GATED_TOOL_GROUPS` one tuple `(PEOPLE_TOOL_NAMES, "features", "people", "", False)` with `PEOPLE_TOOL_NAMES = frozenset({"directory_search", "directory_units", "directory_job_description", "directory_job_description_set", "directory_correction_report", "record_help", "help_records_list", "help_record_decide"})` defined just above it (a tool in two groups is hidden when either is off, so `directory` off hides them too).

- [ ] **Step 5: Apply the revision and run the guards**

Run: `.venv/bin/pytest tests/db_pg/test_directory_api_pg.py tests/test_switches.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_roundtrip.py tests/test_backend_split_guard.py -q && python3 scripts/verify_syncmap.py`
Expected: PASS (the directory fixture migrates to head, so the revision applies and round-trips); no syncmap error.

- [ ] **Step 6: Commit** — `feat(people): switch, schema and shared readers`

**depends_on:** none. Lands first (every other task builds on its schema); the integrator re-checks its id against `origin/rnd` in Task 9.
**merge_magnets:** `app/switches.py` (one block after `directory`), `app/api/admin.py` (one hint entry), `app/api/server_config_layout.py` (one entry), `docs/feature-flags.md` (one row, appended), `src/models/__init__.py` (one import line), `src/repositories/__init__.py` (four registry entries, four factories, four `__all__` names), `migrations/HEAD`, `app/api/mcp/foundation_tools.py` (`PEOPLE_TOOL_NAMES` + one `_FEATURE_GATED_TOOL_GROUPS` tuple).
**changelog_bullet_hint:** the `people` rollout switch (needs `directory`), Postgres only.
**doc_notes:** `docs/feature-flags.md` row; nothing user-facing yet.
**Done when:** Step 5 passes and `alembic upgrade head` then `alembic downgrade -1` on a throwaway Postgres leaves the schema as before.

---

### Task 2: People search, units, person cards and Job Descriptions (REST, CLI, MCP)

**Files:**
- Create: `src/people/search.py`, `src/people/cards.py`, `src/people/also_owns.py`, `app/api/people.py`
- Modify: `app/api/directory.py` (`DirectoryPerson` gains the new fields; `get_directory_person` fills them through `src.people.cards.enrich(found, user)` when `people_enabled()`), `app/main.py` (register `people_router` after `directory_router`)
- Modify: `cli/commands/directory.py` (commands `search`, `units`, a `job-description` sub-typer with `show` and `set`, `correction` is Task 5's)
- Modify: `app/api/mcp/foundation_tools.py` (tools `directory_search`, `directory_units`, `directory_job_description`, `directory_job_description_set` next to `directory_unit`; their names in `FOUNDATION_TOOL_NAMES`), `src/mcp_tooling.py` (titles), `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py` (`_COHORT`)
- Modify: `src/audit_posture.py`, `src/audit_events.py`, `docs/api-reference.md`, `tests/db_pg/test_get_status_parity_sweep.py`
- Create: `tests/db_pg/test_people_api_pg.py` (class `TestPeopleSearchAndJobDescription`)

**Interfaces:**
- Consumes: Task 1's readers, `src.directory.resolve.person`, `resolve.attributes_for_users`, `directory_repo().attributes_by_email()`, `users_repo().list_all()`.
- Produces: `src.people.search.search(user: dict, *, q: str, view: str, unit: list[str] | None, include_agents: bool, limit: int, offset: int) -> dict` (a `PeopleSearchResponse` dict), `src.people.search.unit_tree() -> dict`, `src.people.cards.enrich(card: dict, user: dict) -> dict`, `src.people.cards.person_agents(owner_id: str, caller_id: str) -> tuple[list[dict], int]`. Task 5 imports `PersonRef` building from `src.people.cards.person_ref(email, account)`.

- [ ] **Step 1: Write the failing class in `tests/db_pg/test_people_api_pg.py`**

One helper `_set_switches(tmp_path, directory=True, people=True)` writing both keys (the `_set_directory_switch` shape). Tests, a handful only: (a) after an `hr` import of three people (one manager) and a Job Description `PUT` with a responsibility "Stripe reconciliation" for one of them, `GET /api/directory/people?q=stripe` lists that person first with `matched_responsibility == 0`, and `q=strípé` (accents) finds the same row; `view=leads` lists only the manager; an account with no directory row appears with `in_directory: false`. (b) `PUT /api/directory/me/job-description` with 21 responsibilities or a 121-character line answers 422; with an agent sandbox credential (`chat_session_id` claim, the way `tests/` mints one for `agent_create`'s `person_credential_required` check) answers `403 person_credential_required`. (c) parametrized over the four new GET routes: with `people` off each answers `409 people_disabled`, and `GET /api/directory/person` returns no `job_description` key value other than `null`.

- [ ] **Step 2: Search**

`search()` loads in one pass: `directory_repo().attributes_by_email()`, active persons from `users_repo().list_all()`, `job_descriptions_repo().all_rows()`, `directory_repo().managers()`. Person rows: every directory email plus every active person account without one. Haystack per person: name, email local part, title, `" / ".join(unit_path or [unit])`, then each responsibility's `text` and `note`; a person matches when every folded term is in the haystack; `matched_responsibility` is the first responsibility index whose own text+note contains at least one term. Rank: rows with `matched_responsibility is not None` first, then `fold(name or email)`. `view=my_unit`: the caller's directory `unit_path` must exist (else `items=[]`, `view_unavailable="not_in_directory"`); keep rows whose path starts with it. `view=leads`: rows whose email is in `managers()`. `unit=` (parsed with `split_path`): keep rows whose `unit_path` starts with it (agent rows by effective unit). `include_agents=true` adds one row per agent in `visible_agent_ids(caller)` that is not `is_default`, with `accountable` (owner), `under`, effective `unit_path` (from `accountability_for`), `agent.trust`, `agent.status`; drafts only when the caller owns them; haystack: name, role, description, owner's name. `agent_count` per person: count of their ready, visible agents. `needs`: `"you"` when the caller owns the agent and `app.services.agent_activity.run_states_for_owner(caller).attention` has it, `"owner"` when someone else owns it and it is in that owner's attention (read once per distinct owner, only for the page of rows returned). Paginate after ranking; `total` is the matched count. `directory_empty = not directory_repo().has_any_source()`.

- [ ] **Step 3: Units**

`unit_tree()`: build `UnitNode`s from `directory_repo().attributes_by_email()` paths (`member_count` = people at or below, the same rule as `resolve._candidates`, compared by path prefix, never by name substring) and `agent_count` = ready agents whose effective unit is at or below (all agents, not only visible ones: a count is not a listing). Sorted by name.

- [ ] **Step 4: Cards**

`enrich(card, user)`: when `card["user_id"]` is set: `job_descriptions_repo().get` → `job_description`, `job_description_updated_at`, `responsibilities`; `person_agents(owner_id, caller_id)` → the person's non-default agents the caller may see (drafts only when `caller_id == owner_id`), each a `PersonAgent` (with `shared_group_count` from `app.services.library_sharing`'s summary the agents index already uses, `trust`, `under`, `unit_path`), and `private_agent_count` (their ready agents not visible to the caller); `helped_count` from `help_records_repo().helped_counts([owner], now-90d)` unless their Job Description row has `help_counts_hidden`; `backup` = the backup that `backups_for` returns for most of their agents (ties: the agent created first); `escalation` = `place.escalation(...)` minus the owner step; `also_owns` from `src/people/also_owns.py` (metrics: `metric_owners_repo().list_all()` filtered by `owner_user_id`, `href` `/metric-catalog/{id}`; decision domains: the domains the person holds Decision Rights on through a group, found where `src/company_decisions/service.py` computes `owned` for `may_confirm`; curated domains: `src.corporate_memory.who_decides.curated_domains_by_person()[user_id]`; names from the memory-domain repository, `href` only when the caller may open the item); `ask_agent` = the first ready agent of theirs in `_granted_agent_ids(caller)` that the caller does not own; `is_self`. Card without an account: only `is_self` and empty fields. With `people` off, `enrich` is not called and every new field keeps its default.

- [ ] **Step 5: Routes**

`app/api/people.py`: `router = APIRouter(prefix="/api/directory", tags=["directory"])`; every route takes `_gate: None = Depends(require_people)` and the auth from the table; docstrings in the house style of `app/api/directory.py` (what it answers, what it never grants, `409 people_disabled`). `PUT /me/job-description` validates with the Pydantic models (`max_length=20000`, `max_length=20`, the per-line limits), strips each responsibility, drops empty `note`/`cadence`, then `upsert`. `GET /me/job-description` answers an empty `JobDescriptionOut` when no row exists. Each route calls `log_safe(action=…, resource="directory", params={counts only})` exactly as the existing directory routes do (the posture declares the same action, `.claude/rules/api-auth-audit.md` 4).

- [ ] **Step 6: CLI**

`agnes directory search [QUERY] [--view everyone|my-unit|leads] [--unit "A / B"] [--agents] [--limit N] [--json]` (one line per row via `_card`, agents marked `agent` with ` · under <parent>`, the matched responsibility indented under the row); `agnes directory units [--json]` (indented tree with counts); `agnes directory job-description show [--json]`; `agnes directory job-description set [--file PATH|-] [--responsibility TEXT]… [--hide-help-counts/--show-help-counts]` (reads Markdown with `cli.lib.user_input.read_user_text`; `--responsibility` replaces the list; omitted options keep the stored values by reading `show` first). Errors through the module's `_fail`.

- [ ] **Step 7: MCP**

`directory_search(query: str = "", view: str = "everyone", unit: str = "", include_agents: bool = False, limit: int = 20, offset: int = 0) -> dict` (read-only; docstring: "Who in the company answers for something, by name, title, unit or Responsibility… ranks people whose Responsibility matched first and names the matched line… agents only those the person may run… Mirrors ``GET /api/directory/people`` and ``agnes directory search``"); `directory_units() -> dict`; `directory_job_description() -> dict` (the caller's own); `directory_job_description_set(text: str, responsibilities: list[dict] | None = None, help_counts_hidden: bool | None = None) -> dict` (`read_only=False`; reads the current one first so omitted parts keep their value; the docstring says an agent run is refused with `person_credential_required`, it only works through the person's own connector or token). All through `_self_call_client()` + `_raise_for_status_with_detail` as `directory_person` does. Titles in `src/mcp_tooling.py`; parity entries in `tests/test_mcp_tool_parity.py`; `_COHORT` entries `"/api/directory/people": ("directory search", "directory_search")`, `"/api/directory/units": ("directory units", "directory_units")`, `"/api/directory/me/job-description": ("directory job-description show", "directory_job_description")` (the PUT shares the path).

- [ ] **Step 8: Posture, catalog, docs, sweep**

`READ_POSTURE`: `GET /api/directory/people` → `directory.people_read`, `GET /api/directory/units` → `directory.units_read`, `GET /api/directory/me/job-description` → `directory.job_description_read`; `POSTURE`: `PUT /api/directory/me/job-description` → `directory.job_description_update`; `MCP_TOOL_POSTURE` for the four tools (the same actions). `CATALOG` entries (`read`, `read`, `read`, `mutation`) with one-line descriptions. `docs/api-reference.md`: a new `### /api/directory/people, /units and /me/job-description — People` section after `/api/directory`, listing the paths and the new fields of `/api/directory/person`. `_PG_ONLY_ROUTE_EXEMPTIONS` in the GET sweep for the three new parameter-free GETs, reason in the directory entries' words naming `0516_people_section`.

- [ ] **Step 9: Run**

Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py tests/db_pg/test_directory_api_pg.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/db_pg/test_get_status_parity_sweep.py -q && python3 scripts/verify_syncmap.py`
Expected: PASS except the known `/computers` triple-surface failure.

- [ ] **Step 10: Commit** — `feat(people): search, units, person cards and Job Descriptions`

**depends_on:** Task 1.
**merge_magnets:** `app/main.py` (one router line), `src/audit_posture.py` (appended block in `READ_POSTURE`, `POSTURE`, `MCP_TOOL_POSTURE`), `src/audit_events.py` (four entries appended after `directory.unit_read`), `app/api/mcp/foundation_tools.py` (four tool bodies after `directory_unit`, four names in `FOUNDATION_TOOL_NAMES` after `"directory_unit"`), `src/mcp_tooling.py` (four titles after `directory_unit`), `tests/test_mcp_tool_parity.py` (appended block), `tests/test_documentation_api_triple_surface.py` (three `_COHORT` lines after `/api/directory/unit`), `tests/db_pg/test_get_status_parity_sweep.py` (three entries after `/api/directory/unit`), `docs/api-reference.md` (one appended section), `tests/db_pg/test_people_api_pg.py` (creates the file).
**changelog_bullet_hint:** People search (`GET /api/directory/people`, `agnes directory search`, MCP `directory_search`) matching names, titles, units and Responsibilities; units (`/api/directory/units`); a person's card gains Job Description, Responsibilities, agents, helped count, backup and escalation; Job Descriptions (`/api/directory/me/job-description`, `agnes directory job-description`, MCP `directory_job_description_set`).
**doc_notes:** for Task 9's `app/user_docs/people.md`: finding someone, the three views, Responsibilities rank first, what an agent sees (`directory_search` reads as the person running it), opting out of help counts.
**Done when:** Step 9 passes and, on a local app with both switches on, `agnes directory search stripe` and the MCP `directory_search` return the same first row.

---

### Task 3: An agent's place: parent agent, unit and backup through Settings Changes, and `accountability` on the agent read models

**Files:**
- Modify: `app/api/agent_settings_changes.py`
- Modify: `src/people/place.py` (`validated_place`, `place_settings`, `apply_place`)
- Modify: `app/api/agents_admin.py` (`get_agent` adds `out["accountability"]`; `AgentIndexRow` gains `accountability: AgentAccountability | None = None`, filled in `agents_index` with one `accountability_for` call over all rows; model classes `PersonRefOut`, `AgentRefOut`, `EscalationStepOut`, `AgentAccountability` defined in `app/api/people_models.py` (create) and imported here and in Task 2's/Task 5's routers)
- Modify: `app/api/mcp/foundation_tools.py` (`agent_settings_update` gains three parameters)
- Modify: `docs/api-reference.md` (the settings-changes and agents rows say what is new)
- Modify: `tests/db_pg/test_people_api_pg.py` (class `TestAgentPlace`)

**How the Settings Change path is extended (existing functions, one place each):**
- `AGENT_FIELDS` is untouched. Add `PLACE_FIELDS = ("parent_agent_id", "unit_path", "backup_user_id")` and append it to `SETTING_FIELDS` as the last element: `SETTING_FIELDS = (*AGENT_FIELDS, "priorities", "schedules", "check_before", *PLACE_FIELDS)` (strictly additive; another session appends a computer-assignment key after ours). `LABELS` gains `"parent_agent_id": "Under"`, `"unit_path": "Unit"`, `"backup_user_id": "Backup"`.
- `AgentSettingsPatch` gains `parent_agent_id: str | None = None`, `unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = Field(default=None, max_length=16)`, `backup_user_id: str | None = None`. An explicit `null` (present in `model_fields_set`) clears; an empty `unit_path` list clears.
- `current_settings(agent, owner_id)` adds the three keys from `src.people.place.place_settings(agent_id)` (parent id, stored `unit_path`, backup user id or `None`), so `_before` captures them and `_undo_locked` restores them through `apply_values` with no new code.
- `plan_patch(body, current, owner)` validates: when any place key is in `body.model_fields_set` and not `people_enabled()` → `HTTPException(409, people_disabled)`; else `values.update(validated_place(agent, requested, owner_id))` where `requested` holds only the keys present. `plan_patch` has no agent today; pass it as a new keyword `agent: dict | None = None` from `change_agent_settings` (the only caller that needs it; `own_setup_proposal` never carries place keys). `_same` already treats `None`/`[]` as equal-to-unset correctly for these keys.
- `validated_place(agent, requested, owner_id)` (in `src/people/place.py`): `parent_agent_id`: `agents_repo().get_by_id` must exist and not be deleted (`parent_not_found`), have the same `owner_user_id` (`parent_other_owner`), not be the agent (`parent_self`), and the agent must not be in `agent_place_repo().ancestors(parent_id)` (`parent_cycle`); when a parent is set, the agent's own `unit_path` is cleared in the same values (a child follows its parent's unit). `unit_path`: refused with `agent_unit_follows_parent` when the agent has (or the same patch gives it) a parent; a non-empty path must satisfy `directory_repo().unit_path_exists(path)` (`agent_unit_unknown`). `backup_user_id`: `users_repo().get_by_id` must exist (`backup_not_found`), be a person (`backup_not_person`), active (`backup_inactive`), and not the owner (`backup_is_owner`). Errors are `HTTPException(400, {"code": …, "reason": …, "message": …})`, the shape `_err` in that module produces.
- `is_critical` is unchanged: a place change is never critical, so it applies at once in the owner's live human turn and is pending otherwise, like every other Settings Change.
- `apply_values(agent, values, owner, conn)` gains, after the existing writes: `if any(k in values for k in PLACE_FIELDS): src.people.place.apply_place(agent, values, owner_id)`, which calls `agent_place_repo().set_place(agent_id, parent_agent_id=…, unit_path=…)` with the merged current+requested values (this is where the `agents` row is written) and `agent_questions_repo().set_backup(agent_id, values["backup_user_id"], added_by_user_id=owner_id, now=…)` when that key is present (a `None` clears the flag only and keeps the Agent Contact).
- `_change_rows` shows the agent name for `parent_agent_id`, `" / ".join` for `unit_path`, and the person's name for `backup_user_id` (names read once per row).
- Later, a web editor or an admin action for the place reuses exactly this path (a Settings Change with Undo); the agent update route `PUT /api/v1/agents/{agent_id}` and `agnes agent update` stay without these fields. There is no CLI for Settings Changes on `rnd` (the routes are `_EXEMPT` with `_AGENT_SETTINGS_CHANGES_REASON` in `tests/test_documentation_api_triple_surface.py`), so in v1 a person sets an agent's place by asking an agent in chat (`agent_settings_update`); the reason text is extended in Step 5 to say so.

- [ ] **Step 1: Write the failing class `TestAgentPlace`**

Seed one owner with three agents A, B, C and a second owner with agent X; import a directory with units `Finance / Controlling` and `Finance / Treasury`. Drive `POST /api/v1/agent-settings-changes` with the owner's posting session the way the existing settings-changes tests mint one (find them with `grep -rl agent-settings-changes tests/`): (a) B under A applies (`status: applied`), then A under B answers `400 agent_parent_invalid` `parent_cycle`, B under X answers `parent_other_owner`, `unit_path` on B answers `agent_unit_follows_parent`, an unknown path on A answers `agent_unit_unknown`; (b) `backup_user_id` = a deactivated user answers `backup_inactive`; = an active colleague applies, `GET /api/v1/agents/{B}` shows `accountability.parent == {id: A}`, `unit_path` equal to A's (`unit_source: "parent"`), `escalation` roles `owner, manager` and `GET /api/v1/agents/{A}` shows the backup and `children == [B]`; (c) undo of the backup change (`/undo`) leaves no backup flag and keeps the Agent Contact.

- [ ] **Step 2: Implement the settings-change extension and `src/people/place.py` functions** (the bullets above).

- [ ] **Step 3: `accountability` on the read models**

`get_agent`: `if people_enabled(): out["accountability"] = accountability_for([row], user["id"])[row["id"]]`. `agents_index`: one `accountability_for(rows, user["id"])` call, set on each `AgentIndexRow`; omit the key when unset (mirror `_omit_unset_avatar`). Both cost a fixed number of queries per request regardless of the number of agents.

- [ ] **Step 4: MCP**

`agent_settings_update` gains `parent_agent_id: str | None = None`, `unit_path: list[str] | None = None`, `backup_user_id: str | None = None`; after building `payload["patch"]`, each place parameter that is not `None` goes in with `""` (or `[]` for `unit_path`) sent as JSON `null`. Docstring adds one paragraph: "Where the agent sits: `parent_agent_id` puts it under another agent of the same person (`""` removes it; the agent then follows that agent's unit), `unit_path` places it in a directory unit other than the owner's, `backup_user_id` names the colleague who answers for it when the owner cannot (`""` removes the backup). Refusals: `agent_parent_invalid`, `agent_unit_follows_parent`, `agent_unit_unknown`, `agent_backup_invalid`, `people_disabled`."

- [ ] **Step 5: Docs and the exemption reason**

`docs/api-reference.md`: in the agent settings changes section, the three new patch keys and their refusals; in the agents section, the `accountability` object. `_AGENT_SETTINGS_CHANGES_REASON`: append "; an agent's place (parent agent, unit, backup) is set the same way". No new route, so no posture entry.

- [ ] **Step 6: Run**

Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py -k AgentPlace -q && .venv/bin/pytest $(grep -rl agent-settings-changes tests/ | tr '\n' ' ') tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q && python3 scripts/verify_syncmap.py`
Expected: PASS except the known `/computers` triple-surface failure.

- [ ] **Step 7: Commit** — `feat(people): an agent's parent, unit and backup as Settings Changes`

**depends_on:** Task 1.
**merge_magnets:** `app/api/mcp/foundation_tools.py` (`agent_settings_update` signature, body and docstring only), `tests/test_documentation_api_triple_surface.py` (`_AGENT_SETTINGS_CHANGES_REASON` text only), `docs/api-reference.md` (two edited paragraphs in the agents and settings-changes sections), `tests/db_pg/test_people_api_pg.py` (appended class). `app/api/agent_settings_changes.py` is shared with the session that adds a computer-assignment key: `SETTING_FIELDS` and `LABELS` are appended to, never reordered.
**changelog_bullet_hint:** an agent can sit under another agent of the same person, in a directory unit other than its owner's, and have a backup (an Agent Contact marked as backup), all as Settings Changes with Undo through `agent_settings_update`; agent responses gain `accountability` (owner, backup, parent, unit, escalation owner → backup → owner's manager, agents under it).
**doc_notes:** for `people.md`: an agent's place, that placing never moves access or accountability, that the backup is an Agent Contact, escalation order, how to ask your agent to set them.
**Done when:** Step 6 passes and, in a local chat as the owner, "put the refund monitor under the controlling agent and make Petra its backup" produces one applied change with Undo.

---

### Task 4: Help Records and their Inbox card (REST, CLI, MCP, notifications)

**Files:**
- Create: `app/api/help_records.py`, `cli/commands/help_records.py`
- Modify: `src/repositories/help_records_pg.py` (the rest of the methods), `app/main.py`, `cli/main.py`
- Modify: `app/notifications.py` (`_REASONS["help_record"] = "An agent recorded that it helped you"`, `"help_record"` in `NEEDS_YOU_KINDS`)
- Modify: `app/api/mcp/foundation_tools.py` (`record_help`, `help_records_list`, `help_record_decide`), `src/mcp_tooling.py`, `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py`
- Modify: `src/audit_posture.py`, `src/audit_events.py`, `docs/api-reference.md`, `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py` (only if it sweeps parameter-free POSTs)
- Modify: `tests/db_pg/test_people_api_pg.py` (class `TestHelpRecords`)

**Interfaces:**
- `HelpRecordsPgRepository`: `record(row: dict, *, since: datetime, per_hour: int, per_session: int) -> dict` (one transaction with `pg_advisory_xact_lock(hashtext('help:' || helped_user_id))`, counts the helped person's rows since `since` and, when `session_id` is set, the session's rows, raising `HelpRateLimited(scope)` before insert — the `cant_answer_reports_pg.py::file` shape), `get(record_id) -> dict | None`, `list_for(user_id, *, as_: str, state: str | None, limit: int, offset: int) -> tuple[list[dict], int]`, `decide(record_id, *, state: str, expect: tuple[str, ...]) -> dict | None` (`UPDATE … SET state=:s, decided_at=now() WHERE id=:id AND state = ANY(:expect) RETURNING *`), and Task 1's `helped_counts`. `HelpRateLimited` is exported from the module.
- Constants in `app/api/help_records.py`: `PER_HOUR = 20`, `PER_SESSION = 3`.

- [ ] **Step 1: Write the failing class `TestHelpRecords`**

(a) A person's own token posting answers `403 help_agent_required`; an agent session of owner O driven by person P (the shared-agent runtime principal, minted as the existing shared-agent tests mint it) posting `{what: "Reconciled the March Stripe payouts"}` answers 201 with `helper.user_id == O`, `helped.user_id == P`, `state: recorded`, and P's `GET /api/notifications` has one `help_record` item in Needs you; the same post from O's own session answers `409 help_self`; the fourth post in one session answers `429 help_rate_limited` `scope: session`. (b) P confirms (`decide confirm`): the Inbox item is resolved, O's `GET /api/directory/person?email=O` shows `helped_count == 1`; O cannot `confirm` (`403 help_decide_forbidden`) but can `hide`; a third person's `GET /api/v1/help-records` does not list it.

- [ ] **Step 2: Routes**

`router = APIRouter(prefix="/api/v1/help-records", tags=["help-records"])`, each with `Depends(require_people)`. `POST ""`: `agent_id = app.auth.access.request_agent_id(request, user)`, else `403 help_agent_required`; `agent = agents_repo().get_by_id(agent_id)`; `helper = agent["owner_user_id"]`; `helped = getattr(user, "caller_user_id", None) or user["id"]` (the person the session acts for; verify against `app/auth/session_principal.py::AgentPrincipal` while implementing); `helper == helped` → `409 help_self`; `session_id = app.auth.session_binding.request_chat_session_id(request, user)`; `record(…)`; on `HelpRateLimited` → `429 help_rate_limited` with `scope`. Then `publish_notification(helped, {"kind": "help_record", "title": f"{agent name} says it helped you: {what}", "body": f"Confirm it and it counts on {owner name}'s card. Only the two of you see what it says.", "event_key": f"help_record:{id}", "url": f"/people/{quote(helper_email)}", "target_type": "help_record", "target_id": id})`. `GET ""`: the caller's rows (`as=all|helper|helped`, optional `state`). `POST "/{record_id}/decide"`: not a party → `404 help_record_not_found`; `confirm`/`decline` only by the helped person from `recorded` (else `403 help_decide_forbidden` or `409 help_record_decided`); `hide` by either party from any state other than `hidden`; then `resolve_notifications(f"help_record:{id}", {"confirm": "Confirmed", "decline": "Not really", "hide": "Hidden"}[d], by_user_id=user["id"])`. Every response is a `HelpRecordOut` built with `PersonRef`s from `users_repo().get_info_by_ids`; `you_are` from the caller. `log_safe` params: `record_id`, `agent_id`, never `what` or `ref`.

- [ ] **Step 3: CLI**

New `help_records_app = typer.Typer(help="Records of an agent helping someone, which the helped person confirms.")` registered in `cli/main.py` as `help-records` in the panel the `directory` group uses: `agnes help-records list [--as all|helper|helped] [--state …] [--json]`, `agnes help-records decide RECORD_ID confirm|decline|hide`, `agnes help-records record WHAT [--ref REF] [--run-id ID]` (for an agent's sandbox, where the CLI carries the session credential; from a terminal it prints the `help_agent_required` refusal).

- [ ] **Step 4: MCP**

`record_help(what: str, ref: str = "", run_id: str = "") -> dict` (`read_only=False`; docstring: "At the end of a session or run in which you did something concrete for the person you work for that no automatic record catches, state it in one line (≤120 characters, your own words, never a quote of the conversation) … the person confirms it from their Inbox; it then counts on your owner's card; only the two of them see the line. At most 3 per session. Refused for your owner themself (`help_self`). Mirrors ``POST /api/v1/help-records`` and ``agnes help-records record``."), `help_records_list(as_: str = "all", state: str = "") -> dict`, `help_record_decide(record_id: str, decision: str) -> dict` (refused for an agent run: the decide route takes `require_person_credential`). Titles: "Record That You Helped Someone", "List Help Records", "Confirm Or Hide A Help Record". `_COHORT`: `"/api/v1/help-records": ("help-records list", "help_records_list")`, `"/api/v1/help-records/{record_id}/decide": ("help-records decide", "help_record_decide")`.

- [ ] **Step 5: Posture, catalog, docs, sweeps**

`POSTURE`: `POST /api/v1/help-records` → `help_record.record`, `POST /api/v1/help-records/{record_id}/decide` → `help_record.decide`; `READ_POSTURE`: `GET /api/v1/help-records` → `help_record.list_read`; `MCP_TOOL_POSTURE` for the three tools. `CATALOG` (`mutation`, `mutation`, `read`). `docs/api-reference.md` section `### /api/v1/help-records — Help Records`. GET sweep exemption for `GET /api/v1/help-records`.

- [ ] **Step 6: Run**

Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py -k HelpRecords -q && .venv/bin/pytest tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/db_pg/test_get_status_parity_sweep.py -q && python3 scripts/verify_syncmap.py`
Expected: PASS except the known `/computers` failure.

- [ ] **Step 7: Commit** — `feat(people): Help Records with an Inbox confirmation`

**depends_on:** Task 1. (Task 2 reads `helped_counts`, which Task 1 provides, so 2 and 4 run in parallel.)
**merge_magnets:** `app/main.py` (one router line), `cli/main.py` (one import, one `add_typer`), `app/notifications.py` (one `_REASONS` entry, one `NEEDS_YOU_KINDS` entry, both appended), `src/audit_posture.py` (appended block in `POSTURE`, `READ_POSTURE`, `MCP_TOOL_POSTURE`), `src/audit_events.py` (three entries appended), `app/api/mcp/foundation_tools.py` (three tool bodies appended in one block, three names in `FOUNDATION_TOOL_NAMES`), `src/mcp_tooling.py` (three titles), `tests/test_mcp_tool_parity.py` (appended block), `tests/test_documentation_api_triple_surface.py` (two `_COHORT` lines appended), `tests/db_pg/test_get_status_parity_sweep.py` (one entry appended), `docs/api-reference.md` (one appended section), `tests/db_pg/test_people_api_pg.py` (appended class).
**changelog_bullet_hint:** Help Records: an agent records in one line that it helped the person it works for (`record_help`, `POST /api/v1/help-records`, `agnes help-records`), rate-limited; the helped person confirms, declines or hides it from the Inbox; confirmed records count on the owner's card for 90 days; only the two parties see the line.
**doc_notes:** for `people.md`: what a Help Record is, who sees what (counts public, the line private to the two), confirm/decline/hide, turning counts off on your card.
**Done when:** Step 6 passes and on a local app an agent session's `record_help` makes a Needs-you item appear for the person driving it.

---

### Task 5: Correction reports, orphaned agents and their admin-queue items (REST, CLI, MCP)

**Files:**
- Create: `app/api/admin_people.py` (admin routes), and add `POST /corrections` to `app/api/people.py` (the people router from Task 2; if Task 2 is not merged yet, create the route in `app/api/people_corrections.py` with the same prefix and register it separately)
- Modify: `src/repositories/directory_corrections_pg.py`, `src/repositories/agent_place_pg.py` (`orphans`), `app/api/admin_directory.py` (the `directory_source_reserved` 422 from Task 1's `replace_source` guard)
- Modify: `src/repositories/admin_queue_items_pg.py` (`_QUEUES["directory_corrections"]`, `_QUEUES["orphaned_agents"]`), `app/web/admin_signals.py` (two `SignalSpec`s in zone `ZONE_NEEDS_YOU` after `data_requests`, resolvers `_resolve_directory_corrections`, `_resolve_orphaned_agents`, `href="/admin/directory"`), `app/services/admin_queue_notify.py` (every dict and set where the key `data_requests` appears gets the matching entries: the noun pair, the card builder, `NO_BACKLOG_QUEUES` for `orphaned_agents`), `web/src/features/notifications/kinds.ts` (the three admin-queue maps where `data_requests` appears)
- Modify: `app/notifications.py` (`_REASONS["directory_correction_decided"] = "You reported a correction to the directory"`, not Needs you)
- Modify: `cli/commands/directory.py` (`correction`), `cli/commands/admin_directory.py` (`corrections`, `decide`, `orphans`)
- Modify: `app/api/mcp/foundation_tools.py` (`directory_correction_report`), `src/mcp_tooling.py`, `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py`
- Modify: `src/audit_posture.py`, `src/audit_events.py`, `docs/api-reference.md`, `tests/db_pg/test_get_status_parity_sweep.py`
- Modify: `tests/db_pg/test_people_api_pg.py` (class `TestCorrectionsAndOrphans`)

**Interfaces:**
- `DirectoryCorrectionsPgRepository`: `create(row) -> dict`, `count_since(reporter_user_id, since) -> int`, `get(id) -> dict | None`, `list(state: str | None) -> list[dict]`, `open_count() -> int`, `decide(id, *, state, decided_by) -> dict | None` (`WHERE state='open'`).
- `AgentPlacePgRepository.orphans() -> list[dict]`: `SELECT a.id, a.name, a.status, a.owner_user_id, u.email, u.name, u.deactivated_at FROM agents a JOIN users u ON u.id = a.owner_user_id WHERE u.deactivated_at IS NOT NULL AND a.deleted_at IS NULL AND NOT a.is_default` minus personal agents (`personal_agents` rows: a Chief of Staff of someone who left is not transferred), ordered by `u.deactivated_at, a.name`.
- `_QUEUES` entries: `directory_corrections` (source `directory_corrections c`, item `c.id`, since `c.created_at`, waiting `c.state = 'open'`, display `c.about_email AS what, c.field AS field`, state `c.state AS state, {_actor('c.decided_by')} AS actor, {_actor_id('c.decided_by')} AS actor_id`); `orphaned_agents` (source `agents a JOIN users u ON u.id = a.owner_user_id`, item `a.id`, since `u.deactivated_at`, waiting the `orphans()` predicate, display `a.name AS what, u.email AS owner`, state `'open' AS state, NULL AS actor, NULL AS actor_id`). Both resolvers return `None` unless `use_pg() and people_enabled()`.

- [ ] **Step 1: Write the failing class `TestCorrectionsAndOrphans`**

(a) After an `hr` import where Ann's manager is Bob, Ann reports `{about_email: ann, field: manager, proposed: carol@…}`; the 11th report of the day answers `429 correction_rate_limited`; the admin's `GET /api/admin/directory/corrections` shows it with `current: "bob@…"`, `current_source: "hr"`; `apply` makes `GET /api/directory/person?email=ann` show `manager_email: carol@…`, `source: admin`; re-importing `hr` with Ann still under Bob keeps Carol and still replaces a second person's title; Ann's Inbox has a `directory_correction_decided` update. `field: other` with `apply` answers `409 correction_not_applicable`. (b) Deactivating an agent owner (`users.deactivated_at`) makes `GET /api/admin/directory/orphans` list their agent with the backup and the owner's manager as candidates, and `GET /api/admin/queue` (or the signals endpoint the admin overview reads) counts one `orphaned_agents` item.

- [ ] **Step 2: Report route**

`POST /api/directory/corrections` (`require_person_credential`, `require_people`): `about_email` normalized must be a directory row or an account (`404 directory_person_not_found`); 10 per reporter per rolling 24 h (`429 correction_rate_limited`); stores `proposed`/`note` stripped; answers `CorrectionOut` (201) with `current`/`current_source` read from `directory_repo().get(about_email)`.

- [ ] **Step 3: Admin routes**

`router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])` in `app/api/admin_people.py` (registered after `admin_directory_router`), `require_admin` + `require_people`. `GET /corrections?state=open|all` → `CorrectionList` (open first, then newest). `POST /corrections/{correction_id}/decide`: `decline` → state `declined`; `apply`: `field` `other` → `409 correction_not_applicable`; take the person's current attributes (or empty), set `manager_email` (normalized, must contain `@`, else `409 correction_not_applicable`), `title`, or the unit (`proposed` parsed with `split_path`; `unit` = its last part, `unit_path` = the parts when more than one), then `directory_repo().upsert_admin(email, …, imported_by=admin id)` and state `applied`; both publish `directory_correction_decided` to the reporter (`title` "Your correction about ‹name› was applied" / "… was declined", `event_key` `directory_correction:{id}`, `url` `/people/{email}`) and `resolve_target_notifications("admin_queue", "directory_corrections", id, …)` the way `app/api/cant_answer.py::resolve_data_request` resolves its queue row (follow its call exactly). `GET /orphans` → `OrphanList` with candidates: the agent's backup when active, then the owner's directory manager when that email has an active account; transfer stays the existing `POST /api/admin/agents/{agent_id}/transfer-ownership`, one call per agent (no new route).

- [ ] **Step 4: CLI and MCP**

`agnes directory correction EMAIL --field manager|unit|title|other --proposed TEXT [--note TEXT]`; `agnes admin directory corrections [--all] [--json]`, `agnes admin directory decide CORRECTION_ID apply|decline`, `agnes admin directory orphans [--json]` (prints each agent with its candidates and the exact `agnes admin agents transfer …` command the existing admin CLI offers; find it in `cli/commands/admin_agents*.py`). MCP `directory_correction_report(about_email: str, field: str, proposed: str, note: str = "") -> dict` (`read_only=False`, refused for an agent run). The three admin routes get no MCP tool: `_EXEMPT` entries with the reason "the directory's admin queue stays admin-only with no MCP surface (spec 2026-11-06 §3.2: the sources, the import and the admin queue have no MCP write); CLI-reachable via `agnes admin directory corrections|decide|orphans`"; `_COHORT` `"/api/directory/corrections": ("directory correction", "directory_correction_report")`.

- [ ] **Step 5: Posture, catalog, docs, sweep**

`POSTURE`: `POST /api/directory/corrections` → `directory.correction_report`, `POST /api/admin/directory/corrections/{correction_id}/decide` → `directory.correction_decide`; `READ_POSTURE`: `GET /api/admin/directory/corrections` → `directory.corrections_read`, `GET /api/admin/directory/orphans` → `directory.orphans_read`; `MCP_TOOL_POSTURE` `directory_correction_report`. `CATALOG` four entries. `docs/api-reference.md`: the report route in the People section; the three admin routes appended to `### /api/admin/directory`. GET sweep exemptions for the two admin GETs.

- [ ] **Step 6: Run**

Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py -k CorrectionsAndOrphans -q && .venv/bin/pytest tests/db_pg/test_directory_api_pg.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/db_pg/test_get_status_parity_sweep.py -q && .venv/bin/pytest tests -q -k "admin_queue or admin_signals" && python3 scripts/verify_syncmap.py`
Expected: PASS except the known `/computers` failure.

- [ ] **Step 7: Commit** — `feat(people): correction reports and orphaned agents for admins`

**depends_on:** Task 1; Task 2 for the router file (else the fallback file in Step 2).
**merge_magnets:** `app/main.py` (one router line), `app/notifications.py` (one `_REASONS` entry), `src/repositories/admin_queue_items_pg.py` (two `_QUEUES` entries appended after `data_requests`), `app/web/admin_signals.py` (two resolvers, two `SignalSpec`s after `data_requests`), `app/services/admin_queue_notify.py` (entries next to each `data_requests` entry), `web/src/features/notifications/kinds.ts` (two entries in each admin-queue map), `src/audit_posture.py`, `src/audit_events.py`, `app/api/mcp/foundation_tools.py` (one tool, one name), `src/mcp_tooling.py`, `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py` (one `_COHORT` line, three `_EXEMPT` entries appended), `tests/db_pg/test_get_status_parity_sweep.py`, `docs/api-reference.md`, `tests/db_pg/test_people_api_pg.py`. All appended.
**changelog_bullet_hint:** a person reports a wrong manager, unit or title (`POST /api/directory/corrections`, `agnes directory correction`, MCP `directory_correction_report`); admins apply it as an admin edit that an import does not overwrite, or decline it (`/api/admin/directory/corrections`, `agnes admin directory corrections|decide`); agents whose owner was deactivated are listed with their backup and the owner's manager as candidates (`/api/admin/directory/orphans`); both are Needs-you items in the admin queue.
**doc_notes:** for the short admin section of `people.md`: corrections (apply writes source `admin`, which wins over imports), orphaned agents and per-agent transfer (what transfer keeps and revokes, from `app/api/admin_agents.py`'s module docstring), link to `/documentation/admin-directory`.
**Done when:** Step 6 passes and on a local app an applied correction survives `agnes admin directory import` of the same source.

---

### Task 6: Web: `/people`, `/people/$id`, `/people/units`

**Files:**
- Read first: `web/src/patterns/README.md`, `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-decisions.md` (D22, D29–D34, D42, D45, D61–D63), `.claude/rules/ux-principles.md`, `.claude/skills/agnes-conventions/references/web-page.md`, `.claude/skills/agnes-conventions/references/ui.md`
- Create: `web/src/features/people/{api.ts,model.ts,PeopleTable.tsx,PersonSections.tsx,PersonFacts.tsx,UnitTreePane.tsx,UnitDetail.tsx,OrgTree.tsx,JobDescriptionDialog.tsx,CorrectionDialog.tsx,model.test.ts}`
- Create: `web/src/routes/people/index.tsx`, `web/src/routes/people/$id.tsx`, `web/src/routes/people/units.tsx`
- Create: `web/pages/people.json`, `web/pages/people.$id.json`, `web/pages/people.units.json` (shape of `web/pages/computers.json`: `"chrome": "app"`, `"admin": false`, `"guard": "people"`, `"spa": true`, `"state": "flipped"`, `"sheet": true`; titles "People", "Person", "Units")
- Modify: `app/web/spa.py` (`GUARDS["people"] = people_enabled`, imported lazily like its neighbours)

**Interfaces:** consumes the shapes above (typed in `model.ts`), `GET /api/directory/people|units|person`, `GET|PUT /api/directory/me/job-description`, `POST /api/directory/corrections`. `api.ts` follows `web/src/features/computers/api.ts` (`sessionFetch`, `ApiError`, query keys `PEOPLE_KEY`). Produces `model.ts` exports used by Tasks 7 and 8: `PersonRef`, `AgentRef`, `EscalationStep`, `AgentAccountability`, `personHref(email)`, `unitLabel(path)`, `escalationLine(steps)` ("Tomáš Novák, then Petra Svobodová, then Jana Králová").

- [ ] **Step 1: `/people` (IndexPage)**

Route = data hooks + one `IndexPage`. Search box `search={{ server: true, … }}` (the server folds accents); views (D22) Everyone / My unit / Leads (`?view=`); `facets` one Filter menu with Unit (options from `GET /api/directory/units`, flattened with their paths); a toolbar toggle "Show agents" through the pattern's display/toggle slot the catalogue names for an on/off list option (look it up in the README; if the only fit is a facet, it is a facet "Show agents"); list state in the URL (`q`, `view`, `unit`, `agents`). Body: `IndexBody` with three columns: **Person** (name; sub line title · up to two responsibility chips with the matched one first and highlighted, built from catalogue chips, never a hand-styled span; an agent count chip only when `agent_count > 0`; agent rows lead with `AgentAvatar` and the Agent `Badge`, sub line role and `trust`), **Unit** (`unitLabel`), **Reports to** (person: manager name; agent: the accountable person, prefixed "Accountable:" only in the accessible label); the whole row opens the record through `onRowActivate` (person → `/people/{email}`, agent → the agents page link the agents list already uses, `/agents?open=<id>`). Settled rows carry no mark; "Needs you" (owner) and "Needs ‹first name›" (others) through `StatusMark` `quiet`, "Draft" only on a draft's own row. Empty states (D63): `directory_empty` → page-sized "Nobody is in the directory yet" with "An admin imports an HR export." (and for an admin the action "Open Admin → Directory"); no matches → the compact "Clear search and filters"; `view_unavailable` → "You are not in the directory yet, so there is no unit to show." One subtitle sentence: "Who is who, whom they report to and what they answer for."

- [ ] **Step 2: `/people/$id` (DetailPage)**

`$id` is the URL-encoded email. Header (`PageHeader` via `DetailPage` `header`): name, title, one meta line "Reports to ‹manager› · N direct reports · leads N agents · helped N people in 90 days" (each part only when non-zero/known, counts through the plurals helper), primary action "Ask ‹agent›" only when `ask_agent` is set (opens the chat with that agent the way the agents list starts a chat), otherwise "Message" disabled with its reason in the tooltip ("Messages to people are not built yet"); ⋯ menu "Report a correction" (opens `CorrectionDialog`), and on the own card the secondary action "Edit job description" (opens `JobDescriptionDialog`). Lead paragraph: the Job Description through `ProseBlock` (never a second Markdown renderer). Sections, each said once (D31): **Answers for** (responsibilities with note and cadence; empty and not own → section left out; own → "No responsibilities yet · Edit job description"), **Also owns in Agnes** (`ResourceChip`s from `also_owns`, linked when `href`), **Team** (manager, then direct reports as `ListRow`s opening their cards), **Agents** (`ListRow` per `PersonAgent`: avatar, name, role, `trust`, under ‹parent› as the sub line, "Needs you"/"Needs ‹first name›" mark; then "N private agents" as one line when `private_agent_count > 0`). Facts column: Unit (each level linked to `/people/units?unit=…`), Email, Source (the directory source and its date via `Timestamp`), Backup for their agents. A person not in the directory: the header plus one `Note`-free line "Not in the directory" in facts.

- [ ] **Step 3: Dialogs**

`JobDescriptionDialog`: `DialogShell`; the Markdown text in the design-system `Textarea` with a live counter (20 000), responsibilities through `EditableRows` (`text` 120, `note` 200, `cadence` 40, `removable`, `add` up to 20), a toggle "Show how many people my agents helped"; one Save; field errors at their fields; the unsaved-changes guard on dismiss; `meta: { success: 'Job description saved.' }`. `CorrectionDialog`: field select (Manager, Unit, Title, Something else), proposed value, note; Save → `meta: { success: 'Sent to the admins.' }`; `429` shows "You sent 10 reports today; try again tomorrow."

- [ ] **Step 4: `/people/units` (ListPanePage)**

The pane: `UnitTreePane` from the catalogue's tree/list pattern for a pane (as the README names it; `ListPaneHeader` with a search over unit names) built from `UnitTree`; `?unit=` selects. Detail: a `DetailPage` with header (unit name, meta "N people · N agents"), sections People (members from `GET /api/directory/unit`), Agents (agents of the unit grouped under their accountable person, from `GET /api/directory/people?unit=…&include_agents=true`), Sub-units (`ListRow`s). A Display toggle List | Tree (`?display=`): Tree renders `OrgTree`, composed in the feature from design-system components and `AgentAvatar` (no new pattern): people as cards under their manager, agents as cards under their parent agent or else their accountable person, each agent card with the Agent badge and the accountable person's name, no legend, no "answers:" line; expand/collapse state `st[key] ?? defaultFor(kind)` in one function so the first click works. Counts come from the server (`member_count`, `agent_count`), never from name matching.

- [ ] **Step 5: `model.test.ts`** (the only vitest file): `buildOrgTree(rows)` places an agent under its parent agent, else under its accountable person, and never under a person who is not its accountable person; the expand default opens on the first toggle.

- [ ] **Step 6: Run**

Run: `pnpm --dir web install && pnpm --dir web check && pnpm --dir web test -- people`
Expected: PASS (archetype guard, catalogue coverage, design-system baseline, list-toolbar guard, list-row guard, ux tests).

- [ ] **Step 7: See it** — with the `verify-agnes-app` skill: import a small directory, set a Job Description, open `/people?q=stripe`, a card, `/people/units?display=tree`; capture screenshots for the PR.

- [ ] **Step 8: Commit** — `feat(people): People pages`

**depends_on:** Task 1 (for `GUARDS`); builds against the shapes above, so it starts in parallel with Tasks 2–5 and is verified live once Task 2 is merged.
**merge_magnets:** `app/web/spa.py` (one `GUARDS` entry appended). Owns `web/src/features/people/model.ts` (Tasks 7 and 8 import from it; they add their own files, not lines to it).
**changelog_bullet_hint:** the People pages: search with Everyone / My unit / Leads and a unit filter, a toggle that mixes in agents; a person's page; Units as a list or a tree of people and agents. Reachable at `/people` (the rail entry follows separately).
**doc_notes:** the page names, labels and the empty state wording, for `people.md`.
**Done when:** Step 6 passes and Step 7's screenshots show the three pages with real data.

---

### Task 7: Web: the agent's `PlaceSection` and the Help Record card in the Inbox

**Files:**
- Modify: `app/api/agents_admin.py` (`update_agent`: the place keys `parent_agent_id`, `unit_path`, `backup_user_id` are accepted on `UpdateAgentRequest` as optional, popped before the `_UPDATABLE_FIELDS` check, refused with `409 people_disabled` while `people` is off, validated with `src.people.place.validated_place` and applied with `apply_place` by the owner only (`403` otherwise), audited as `agent.update` with the keys named; the response carries the fresh `accountability`; `_UPDATABLE_FIELDS` and the frozen `agents` repository pair are not touched), `docs/api-reference.md` (the three keys on the agent update row)
- Create: `web/src/features/people/PlaceSection.tsx` (exported; the agent panel's owner mounts it in the About tab of `web/src/features/agent-builder/` that PR #6807 brought to `rnd`; this task mounts nothing)
- Create: `web/src/features/people/placeApi.ts` (the PUT with the place keys and the Undo that PUTs the previous values back, in the toast pattern the About tab uses for rename and Job: read `web/src/features/agent-builder/useAboutPage.tsx` and `aboutModel.ts` first and copy their shape)
- Create: `web/src/features/notifications/panels/HelpRecordPanel.tsx`
- Modify: `web/src/features/notifications/panels/panelFor.ts` (a `{ name: 'help_record'; recordId: string }` spec for `item.kind === 'help_record'`), `web/src/features/notifications/panels/KindPanel.tsx` (render it), `web/src/features/notifications/kinds.ts` (`help_record: { label: 'Help Record', glyph: 'agent', tone: 'agent' }`, `directory_correction_decided: { label: 'Directory correction', glyph: 'flag', tone: 'neutral' }`)

**Interfaces:** `PlaceSection({ agentId, accountability, canEdit }: { agentId: string; accountability: AgentAccountability; canEdit: boolean })` from `../people/model`. It renders, from patterns and design-system components only: Unit (`unitLabel`, "Owner's unit · ‹unit›" when `unit_source === 'owner'`; with `canEdit`, **Change** opens the unit picker over `GET /api/directory/units`), Accountable person (linked to `/people/{email}`), Backup (or nothing; with `canEdit`, a picker over the agent's contacts from `GET /api/v1/agents/{id}/contacts`), Under ‹parent› only when `parent` is set (never "Reports to"; with `canEdit`, a picker over the owner's other agents), the escalation line (`escalationLine`), and the agents under it as `ListRow`s. Each edit is one `PUT /api/v1/agents/{id}` with that key, and the toast's Undo PUTs the previous value back; the refusals (`agent_parent_invalid` with its reason, `agent_unit_follows_parent`, `agent_unit_unknown`, `agent_backup_invalid`) are shown in the picker in plain words. The agent panel's owner mounts it in its About tab later; this task changes no file under `web/src/features/agents-list/`.

- [ ] **Step 0: the route** — `update_agent` accepts the place keys as above; `.venv/bin/pytest tests/db_pg/test_people_api_pg.py -k AgentPlace` still passes and one assertion in that class covers a PUT with `unit_path` and a PUT back.

- [ ] **Step 1: `PlaceSection`** as specified, with a Storybook-free usage example in its own file's tests only if Task 6's single vitest file has room; otherwise verified in Step 4.

- [ ] **Step 2: `HelpRecordPanel`**: reads `GET /api/v1/help-records?as=helped` and finds `target_id`; shows the agent's avatar and name, "‹owner›'s agent says it helped you", the `what` line, buttons Yes (primary), No (secondary) and a hide × (invisible icon button with the label "Hide"); after a decision, one line on what others now see ("Tomáš's card now counts you among the people his agents helped. Only the two of you see this line." / "Nothing is counted." / "Hidden from both of you."); `meta: { success: { inPlace: true } }`; invalidates the inbox queries the panel neighbours invalidate.

- [ ] **Step 3: Run** — `pnpm --dir web check`. Expected: PASS.

- [ ] **Step 4: See it** — with `verify-agnes-app`: an agent session records help; the helped person opens the Inbox item and confirms; the helper's `/people/{email}` meta shows "helped 1 person in 90 days". Mount `PlaceSection` in a scratch route locally to look at it, and do not commit that mount.

- [ ] **Step 5: Commit** — `feat(people): PlaceSection and the Help Record Inbox card`

**depends_on:** Task 6 (`model.ts`), Task 3 (merged), Task 4 for the live check.
**merge_magnets:** `web/src/features/notifications/kinds.ts` (two entries appended to `KINDS`; Task 5 appends to the admin-queue maps of the same file), `panelFor.ts` and `KindPanel.tsx` (one branch each).
**changelog_bullet_hint:** the Inbox shows a Help Record with Yes, No and hide, and says what others now see.
**doc_notes:** the Inbox wording for `people.md`.
**Done when:** Step 3 passes and Step 4 shows the count change after Yes.

---

### Task 8: Web: `/admin/directory`

**Files:**
- Create: `web/src/routes/admin/directory.tsx`, `web/src/features/admin-directory/{api.ts,CorrectionsPanel.tsx,TransferDialog.tsx}`
- Create: `web/pages/admin.directory.json` (`"chrome": "admin"`, `"admin": true`, `"guard": "people"`, `"section_tabs": true` as `web/pages/admin.agents.json`)
- Modify: `app/web/admin_nav.py` (a "Directory" entry next to `/admin/access/people`, gated by `people_enabled`) only if that file gates entries by itself; if gating needs `app/web/nav_availability.py`, leave the nav entry to the session that owns it and say so in the PR

**Interfaces:** `GET /api/admin/directory/sources` (exists), `GET /api/admin/directory/corrections`, `POST /api/admin/directory/corrections/{id}/decide`, `GET /api/admin/directory/orphans`, `POST /api/admin/agents/{agent_id}/transfer-ownership` (exists, body `{new_owner_user_id}`).

- [ ] **Step 1: The page** — one `IndexPage`: the notice slot holds one `Note` list (D62) with only the Needs-you items: "N correction reports" with Review, "N agents without an active owner" with Transfer; the body is the sources table (source, imported, people, with an account, without one; `Timestamp` for dates). No switches card, no explanatory paragraph; one subtitle sentence. Import stays where it is today (CLI); the page links to `/documentation/admin-directory` from the ⋯ menu.

- [ ] **Step 2: Review** — `CorrectionsPanel` in a `SidePanel` `docked`: per report the person, the field, the current value and its source, the proposed value, the reporter and their note, Apply (primary) and Decline (secondary), each with a mutation success message; a decided report leaves the list.

- [ ] **Step 3: Transfer** — `TransferDialog` (`DialogShell`): one row per orphaned agent with a select of its candidates ("Backup · Petra", "Manager · Jana"), the sentence "Each agent is transferred on its own. Its settings, schedules, memories and grants stay; its tokens are revoked and its webhooks removed." (verify against the admin transfer route's docstring and use its words), Transfer runs the existing route once per agent and shows a per-agent result; a failure names the agent and keeps it in the list.

- [ ] **Step 4: Run** — `pnpm --dir web check`. Expected: PASS.

- [ ] **Step 5: See it** — with `verify-agnes-app`: one correction applied, one agent transferred.

- [ ] **Step 6: Commit** — `feat(people): Admin → Directory`

**depends_on:** Task 5 (live check), Task 6 (`model.ts` types).
**merge_magnets:** `app/web/admin_nav.py` (one entry, conditionally, see Files).
**changelog_bullet_hint:** Admin → Directory shows the sources, the open correction reports to apply or decline, and agents without an active owner to transfer to their backup or the owner's manager.
**doc_notes:** the admin wording for the short admin section of `people.md`.
**Done when:** Step 4 passes and Step 5 is captured.

---

### Task 9: Words, docs, snapshot, integration and the PR

**Files:**
- Create: `app/user_docs/people.md` (front matter `title: People`, `summary: Find who is who, whom they report to, what they answer for and which agents they run.`, `section:` the one `agent-exchanges.md` uses, `order:` next free, `requires: people`)
- Modify: `GLOSSARY.md` (through the `agnes-domain-language` skill), `changelog.d/people-section.md` (create), `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

- [ ] **Step 1: `people.md`** — sections: Finding someone (search, views, Responsibilities rank first, Show agents); A person's page (what each part means, the helped count); Your Job Description (edit, Responsibility lines, turning help counts off); An agent's place (accountable person, backup as an Agent Contact, under another agent, unit; escalation owner → backup → owner's manager; how to ask your agent to set them; placing never moves access); Help Records (who sees what; confirm, decline, hide); Reporting a correction; From the command line and MCP (`agnes directory search|units|job-description|correction`, `agnes help-records`, the MCP tools); For admins: Corrections and orphaned agents (short, linking `/documentation/admin-directory` for the import, which PR #6748 documents; no parallel admin page). Words from the glossary.

- [ ] **Step 2: Glossary** — new entries, written as built (no "_(not built yet)_"): **Job Description** (what one person declares they own and should be contacted about, published for everyone signed in; _Avoid_: profile text, bio, role description, Capability), **Responsibility** (one line of a Job Description, searchable, with an optional note and cadence; _Avoid_: duty, accountability, function), **Help Record** (one line an agent records saying it helped a person with something, which that person confirms, declines or hides; counts are shown on the agent owner's card, the line only to the two; _Avoid_: kudos, credit, thanks, contribution, assist). Amend **Agent Contact** (one contact may be marked as the agent's **Backup**) and **Directory** (an admin edit from a correction report is source `admin` and wins over an import). People is the section label; "org chart" stays on the avoid list except for a drawing.

- [ ] **Step 3: Changelog fragment** — `changelog.d/people-section.md`, `### Added`, one bullet per task from the builders' `changelog_bullet_hint`s, naming the `people` switch (needs `directory`), linking only `/documentation/people`.

- [ ] **Step 4: Bring the branch up to `rnd` before the PR is marked ready**

Run: `git fetch origin rnd && git merge origin/rnd`; if `migrations/HEAD` moved: `python3 scripts/dev/renumber_migration.py --base origin/rnd --merge`; then `uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis`, `make update-openapi-snapshot` (regenerates `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`) and `pnpm --dir web gen:api`. Never merge the two generated files by hand.

- [ ] **Step 5: Whole-branch verification**

Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py tests/db_pg/test_directory_api_pg.py tests/test_switches.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_changelog_integrity.py tests/test_backend_split_guard.py tests/db_pg/test_get_status_parity_sweep.py -q && python3 scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q && pnpm --dir web check`
Expected: only the known red tests of `rnd` (`test_changelog_integrity` for the existing fragment, `test_test_value_ratchet`, `test_api_response_typing_ratchet`, `test_documentation_api_triple_surface` for `/computers`) and nothing new.

- [ ] **Step 6: Live check** — the `verify-agnes-app` skill with `directory` and `people` on: the flows of Tasks 2–8 in one pass, screenshots attached to the PR.

- [ ] **Step 7: Open the PR into `rnd`, ready, and report**

`gh pr create --base rnd --title "People section: search, cards, Job Descriptions, agents in the structure, Help Records, corrections" --body-file <body>`; the body: what is in (the task list), what is out (rail entry by the rail session, mounting `PlaceSection` by the agent-panel session, directory sync, Capabilities, hiring), the migration id, the tests added and why (basic coverage of a new feature), verification outcomes, and the footer `🤖 Generated with [Claude Code](https://claude.com/claude-code)` plus the session link. Do not merge: Zdeněk merges into `rnd` himself. Report: the PR number, the migration id as it stands after Step 4, and what to verify on the R&D instance (turn on `directory` and `people`; import a directory; search by a Responsibility; set an agent's place from chat; record and confirm a Help Record; apply a correction and re-import; deactivate an owner and transfer their agent).

**depends_on:** Tasks 1–8.
**merge_magnets:** `GLOSSARY.md` (three entries appended, two amended in place), `changelog.d/people-section.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, `migrations/HEAD` (only through the renumber script).
**changelog_bullet_hint:** — (writes the fragment).
**doc_notes:** `app/user_docs/people.md` is the one user page; the admin import stays on `admin-directory.md` from PR #6748.
**Done when:** Step 5 shows nothing new red, the PR is open and ready into `rnd`, and the report above is sent.
