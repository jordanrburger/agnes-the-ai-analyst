# Brain Score Implementation Plan — overview and shared contracts

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read this overview before any phase plan: it fixes the names every phase shares.

**Goal:** Admins keep sets of questions with plain-words expected answers; Agnes answers each one as a real person (that person's grants and row policies, admin powers off), every answer and its path are graded, and each run yields a stored, comparable Brain Score shown in Brain.

**Architecture:** A new `src/brain_score/` package (grading, checks derivation, score, drift, diagnosis, service, runner) over a Postgres-only repository, a hardened "run as persona" identity bound to a system-owned chat session, a `brain-score-run` background job, admin REST under `/api/admin/brain-score` with CLI and read-only MCP parity, and React pages inside Brain.

**Tech Stack:** Python 3 / FastAPI / Postgres (Alembic) / existing chat runtime and worker; Typer CLI; React + TanStack Router with `web/src/patterns`.

**Spec:** `docs/superpowers/specs/2026-12-01-brain-score-design.md` (Part 1 for people, Part 2 for builders, Appendix A review findings). UI: `docs/superpowers/specs/2026-12-01-brain-score-ui-mockup.html`.

## Phases (one PR each)

| Phase | Plan file | Depends on | Branch |
|---|---|---|---|
| 1. Grading library and checks derivation | `01-grading.md` | — | `mj/brain-score-grading` |
| 2. Data, authoring REST and CLI, kill switch, settings | `02-data-authoring.md` | 1 from Task 5 on | `mj/brain-score-data` |
| 3. Persona identity (security boundary) | `03-identity.md` | — | `mj/brain-score-identity` |
| 4. Run job, score, drift, diagnosis, run REST/CLI/MCP | `04-runs.md` | 1, 2, 3 | `mj/brain-score-runs` |
| 5. Web pages, user docs, glossary | `05-web.md` | 2, 4 merged | `mj/brain-score-web` |

Phases 1, 2 and 3 run in parallel (Phase 2 merges Phase 1 before its service task). Phase 5 is cut from `main` after Phase 4 merges. Each phase is its own worktree under `.claude/worktrees/<name>`, its own PR, ready (not draft) once its lane passes, with auto-merge armed per `CLAUDE.md` → *Landing a PR*. Phase 1 also carries this plan and the spec into the repo. Every phase's PR says `Ticket: TBD by the coordinator` until the coordinating session names the ticket.

## Global Constraints

- Repo rules in `CLAUDE.md` apply to every task; the ones this feature touches most: 2 (no comments in code), 3 (one `changelog.d/<slug>.md` per user-visible PR), 4 (Postgres-only app state, Alembic revision, `*_repo()` factory), 5 (settings are `instance.yaml` keys read per call, no env vars), 7 (every route has an explicit authorization policy and audit posture), 8 (REST × CLI × MCP parity, docs), 11 (React archetypes from `web/src/patterns/`), 13 (tests are the exception), 17 (glossary), 19 (kill switch), 21 (nothing blocking on the event loop).
- **Tests (rule 13 overrides the TDD default of the plan template).** Verify by running. New tests only for: the grader (port the existing `tests/test_eval_client_set.py` cases from branch `origin/mj/finance-eval-k83-dataset-b4c9d1` plus the review cases in spec §5), the persona authority boundary (security exception), and basic coverage of each new feature. API tests use `shared_app` / `seeded_app`. Each phase plan names its tests and why each is allowed.
- No customer names, no real question sets or answers in the repo. Example data is fictional.
- **Migrations.** Phase 2 (`0705_brain_score`) and Phase 3 (`0705_chat_session_scoring_binding`) each add one revision from today's head `0704_schedule_tool_grants`. Whichever lands second renumbers to the next free number with `python3 scripts/dev/renumber_migration.py`. Phase 4 adds no schema.
- **Kill switch** `brain_score`, `purpose="kill"`, default on, in `app/switches.py`, with its `docs/feature-flags.md` row and RC sweep entry (Phase 2; Phases 4 and 5 extend its description). REST, CLI, MCP, the worker and the user doc (`app/user_docs/brain-score.md`, created in Phase 4) need only `brain_score`. The web menu line and the pages also need the Brain switch `knowledge`.
- **Settings** (`instance.yaml`, `docs/CONFIGURATION.md`), created in Phase 2 and read by Phase 4 through `get_brain_score_settings()`: `brain_score.weights` (default `{trusted: 1.0, sourced: 0.75, improvised: 0.5, wrong: 0.0}`), `brain_score.default_budget_usd` (15.0), `brain_score.parallel_attempts` (2, range 1–4), `brain_score.attempt_timeout_s` (600).
- **LLM calls**: workload `brain_score` (Phase 1 adds it to `WORKLOADS` in `src/observability/llm_context.py`). Purposes: `derive_checks` and `answer_judge` (Phase 1, light route), `diagnosis` (Phase 4, light route), `answer` (Phase 4, the answer turns; unrouted, the agent's own chat model).
- System user: `brain-score-runner@system.local` (Phase 3, constant `BRAIN_SCORE_RUNNER_USER_EMAIL` in `app/auth/system_users.py`).
- Glossary (rule 17), under `## Brain` after **Needs Review**: Phase 2 adds **Brain Score**, **Brain Score set**, **Persona** (scoring), **Expected answer**; Phase 5 adds **Answer changed**, **Leak** (Brain Score), **Asked back**.

## Decided by the coordinator

These close the open questions the phase plans raised.

- **Metric path.** A metric path is `trusted` when a successful `metric_get` returned the named (or any) approved metric with its current definition hash and a later successful query result holds the answer's number. `get_semantic_context` never makes a path trusted.
- **Bash.** A Bash `agnes query` whose result holds the answer's number counts like a `query` result for `sourced`. Bash never makes a path trusted.
- **Narrowed agents.** A persona whose default agent is narrowed (not every mode `'all'`) is blocked in v1: the estimate lists it in `blocked_personas` with a readable reason, adding it warns, and a run leaves it out. A scoring attempt never runs on the in-process tool runtime (Phase 3 refuses it there; Phase 4 always takes the sandbox path).
- **Send to review** proposes at the persona's narrowest scope (`user:<persona_user_id>`), held for a person to widen. The estimate before a set has history is $0.43 per answer.
- **Reordering** questions and **`repeats`** are API and CLI only in v1; the web form has neither. There are no `severity` or `tags` columns in v1 (nothing would set or read them).
- **Archive is reversible**: `POST /sets/{id}/unarchive`, CLI `sets unarchive`, web Unarchive in the ⋯ of an archived set.
- **Blocked personas are left out, not refused**: a confirmed run asks only the personas the caller may use; it is refused only when none remain.

## Shared contracts

Phases must use exactly these names. A phase that finds one impossible stops and asks the coordinating session; it does not rename.

### `src/brain_score/types.py` (Phase 1 creates, everyone imports)

- `ExpectedValue(label: str, value: Decimal, unit: str | None, period: str | None, tolerance: Decimal)` — frozen dataclass.
- `Checks(outcome: Literal["answer", "refuse"], kind: str, values: list[ExpectedValue], known_wrong: list[ExpectedValue], forbidden: list[str], statements: list[str])` — frozen; `to_json() -> dict`, `Checks.from_json(dict) -> Checks`.
- `DerivedChecks(checks: Checks, summary: str)`.
- `AnswerGradeName = Literal["right", "wrong", "asked_back", "correctly_refused", "leak", "needs_review", "incomplete"]`.
- `AnswerGrade(grade: AnswerGradeName, detail: dict)`; `detail["leaked"]` is the list of forbidden figures or names found.
- `PathGradeName = Literal["trusted", "sourced", "improvised", "none"]`.
- `PathGrade(grade: PathGradeName, evidence: dict)`.
- `ToolResult(name: str, args: dict, ok: bool, result_text: str, ids: dict[str, str])` — one tool call and its result from the trace; `ids` holds `certified_query_id`, `metric_id`, `definition_hash` when present.
- `Weights(trusted: float, sourced: float, improvised: float, wrong: float)`; `Weights.from_mapping(data: Mapping | None) -> Weights`.
- `PairResult(question_id: str, persona_id: str, outcome: Literal["answer", "refuse"], points: float | None, answer_grade: AnswerGradeName | Literal["changed", "error", "skipped_budget"], path_grade: PathGradeName, leak: bool, steps: int, cost_usd: Decimal)` — repeats already aggregated.
- `Breakdown(score: int | None, complete: bool, coverage: tuple[int, int], right: tuple[int, int], trusted: tuple[int, int], access: tuple[int, int], leaks: int, median_steps: float | None, cost_usd: Decimal, cost_per_answer_usd: Decimal | None, comparable_to: str | None, change: int | None, regressions: list[tuple[str, str]], fixes: list[tuple[str, str]])`. `coverage` counts pairs.
- `GRADER_VERSION: str = "1"`.

### Phase 1 functions

- `src/brain_score/checks.py`: `derive_checks(question: str, expected_text: str) -> DerivedChecks`; raises `NoCheckableClaim(message: str)` (message `"Say what the answer is, or that it should refuse"`). `DerivedChecks.summary` is one whole sentence that starts "We'll check that" and ends with a period.
- `src/brain_score/grading/numbers.py`: `find_amounts(text: str) -> list[Amount]`; `Amount` has `value`, `start`, `end`, `raw`, `percent`, `scaled`, `grouped`, `currency`, `significant`, `paren`, `currency_code`, `alt_value`, and `is_year` / `money_like`. Phase 4 uses it to rewrite the figure in an expected answer.
- `src/brain_score/grading/answer.py`: `grade_answer(answer: str, checks: Checks, expected_text: str, *, judge: Judge, question: str = "") -> AnswerGrade`. The caller appends the text of any attachment the answer offers to `answer`.
- `src/brain_score/grading/judge.py`: `class Judge(Protocol): def compare(self, *, question: str, expected_text: str, answer: str, claims: Sequence[str] = ()) -> JudgeVerdict`; `JudgeVerdict(same: bool | None, claims: list[tuple[str, bool]], reason: str)`; `JudgeUnavailable(code)`; `LlmJudge` on the server LLM client under workload `brain_score`, purpose `answer_judge`; `JUDGE_VERSION: str = "1"`.
- `src/brain_score/grading/trace.py`: `build_trace(messages: Iterable[dict]) -> list[ToolResult]`; `trace_summary(trace) -> list[dict]` — the attempt `tools` JSON, one `{tool, ok, ids, params, terms}` per call; `definition_keys(trace) -> list[str]`.
- `src/brain_score/grading/path.py`: `classify_path(trace: list[ToolResult], answer: str, checks: Checks, trusted_path: dict | None, current_definition_hashes: Mapping[str, str]) -> PathGrade`. Keys of `current_definition_hashes` are `"certified_query:<id>"` and `"metric:<id>"`. `trusted_path` is accepted as stored (`{"certified_query_id": id}` or `{"metric_id": id}`) and as sent over REST (`{"kind", "id"}`).
- `src/brain_score/score.py`: `attempt_points(outcome: str, answer_grade: str, path_grade: str, weights: Weights) -> float | None` (Phase 4 stores it on every attempt); `aggregate_repeats(attempts: list[dict]) -> list[PairResult]` — each dict carries `question_id, persona_id, outcome, answer_grade, path_grade, points, leak, steps, cost_usd`; it averages the stored `points` and never recomputes them; `compute_breakdown(pairs: list[PairResult], weights: Weights, *, planned_pairs: int, previous: Breakdown | None, previous_plan_hash: str | None, plan_hash: str, previous_pairs: Sequence[PairResult] = ()) -> Breakdown` — regressions and fixes come from `previous_pairs`.
- `src/brain_score/drift.py`: `detect_drift(trace: list[ToolResult], answer: str, checks: Checks, last_right: dict | None) -> dict | None`. `last_right["tools"]` is the stored `trace_summary` JSON. The drift JSON is `{label, old_value, new_value, new_value_text, unit, period, kind: "certified_query" | "metric", id, definition_hash, params, row_scope, returned_text, tool_index}` (values as strings; `returned_text` is the supporting result, at most 2,000 characters). Phase 4 adds `definition_name` before storing it.

### Phase 2: tables and repository

Tables as spec Part 2 §2, with these additions:

- `brain_score_sets.pinned boolean not null default false` (at most one pinned per instance, partial unique index).
- `brain_score_personas.archived_at` (removing a persona is a soft remove).
- `brain_score_expectation_history` stores `expected_text`, `checks`, `checks_summary` in place of the spec's single `expected`.
- `brain_score_runs.idempotency_key`, `job_id`, `stop_reason` (`switched_off`, `cancelled`, `budget`, or a `ScoringAuthorityLost` reason).
- `brain_score_attempts.status` (`pending | running | done | error | skipped`), `slot_order`, `started_at` (the claim time, set by `claim_next_slot`), `finished_at`, `answer_detail` (JSONB: `AnswerGrade.detail`, a content field), `drift_decided_by`, `drift_decided_at`, `review_proposal_id`.

`src/repositories/brain_score_pg.py`: `class BrainScoreRepository`, factory `brain_score_repo()` in `src/repositories/__init__.py`. Methods (all sync; callers offload from the event loop):

- sets: `create_set(title, created_by) -> dict`, `get_set(set_id) -> dict | None`, `list_sets(archived: bool = False) -> list[dict]`, `update_set(set_id, **fields) -> dict`, `archive_set(set_id) -> None`, `unarchive_set(set_id) -> None`, `pin_set(set_id) -> None`, `pinned_set() -> dict | None`
- questions: `add_question(set_id, question, trusted_path, position=None, repeats=1) -> dict`, `update_question(question_id, **fields) -> dict`, `save_question(set_id, question_id, fields, expectations, removed_persona_ids, changed_by) -> dict` (one transaction), `reorder_questions(set_id, ordered_ids) -> None`, `archive_question(question_id) -> None`, `list_questions(set_id) -> list[dict]`
- personas: `add_persona(set_id, user_id, label, reach_note) -> dict`, `remove_persona(persona_id) -> None`, `list_personas(set_id) -> list[dict]`
- expectations: `upsert_expectation(question_id, persona_id, expected_text, checks: dict, checks_summary, changed_by, reason, expected_version: int | None) -> dict` (writes history; raises `StaleExpectation(persona_id)` on version mismatch), `remove_expectation(question_id, persona_id) -> None`, `list_expectations(set_id) -> list[dict]`, `expectation_history(expectation_id) -> list[dict]`
- runs: `create_run(set_id, started_by, started_by_token_kind, plan: dict, plan_hash, estimate_usd, budget_usd, idempotency_key, agnes_version) -> tuple[dict, bool]` (bool: created), `get_run(run_id)`, `list_runs(set_id, limit=20, cursor: str | None = None)`, `set_run_status(run_id, status, **fields)`, `reserve(run_id, usd: Decimal) -> bool` (atomic, false if over budget), `settle(run_id, reserved: Decimal, actual: Decimal) -> None`, `month_cost_usd() -> Decimal`
- attempts: `create_slots(run_id, slots: list[tuple[question_id, persona_id, repeat_index]]) -> None`, `claim_next_slot(run_id, persona_id) -> dict | None` (`FOR UPDATE SKIP LOCKED`), `record_attempt(attempt_id, **fields) -> None`, `get_attempt(attempt_id)`, `list_attempts(run_id)`, `last_right_attempt(question_id, persona_id) -> dict | None`
- **Phase 4 adds** to the same class (conditional updates, so cancel, drift and review races settle in one statement): `transition_run(run_id, from_statuses: tuple[str, ...], to_status: str, **fields) -> bool`, `median_attempt_cost_usd(set_id, limit=200) -> Decimal | None`, `release_slot(attempt_id) -> None`, `decide_drift(attempt_id, *, state, decided_by, answer_grade, points) -> bool` (only where `drift_state = 'open'`), `reopen_drift(attempt_id) -> None`, `claim_review(attempt_id) -> bool` (sets `review_proposal_id = 'pending'` only where it is null), `set_review_proposal(attempt_id, proposal_id: str | None) -> None`.

### Phase 2: settings and access

- `app/instance_config.get_brain_score_settings() -> BrainScoreSettings(weights: dict[str, float], default_budget_usd: float, parallel_attempts: int, attempt_timeout_s: int)`, read per call. Phase 4 turns `weights` into `Weights.from_mapping(...)`.
- `src/brain_score/access.py`:
  - `may_use_persona(caller_user_id: str, persona_user_id: str) -> bool` — the view-as rule: caller is admin with Transcript access, `viewer_still_permitted(caller, persona)`, persona an active person.
  - `visible_fields(caller_user_id: str, persona_user_id: str) -> bool` — same rule; every content field is dropped from a response when false.
- Human credential: the existing `app.auth.dependencies.require_human_credential(request: Request, user: dict = Depends(get_current_user)) -> dict` (refuses agent, service-account and sandbox tokens with 403). Routes that add a persona or start a run add `Depends(require_human_credential)`. No second definition.

### Phase 3: identity

- `app/auth/scoring_identity.py`: `ScoringBinding(run_id: str, attempt_id: str, initiator_user_id: str, acting_user_id: str)` frozen dataclass; claim key `"brain_score"`; `binding_from_claims(claims: dict) -> ScoringBinding | None`; `binding_of_session(session) -> ScoringBinding | None`; `checked_binding(session, claims_binding: ScoringBinding | None) -> ScoringBinding` — the session is live (not archived) and its binding columns match the claim, then `revalidate`; `revalidate(binding: ScoringBinding) -> None` — initiator active and admin, `viewer_still_permitted(initiator, persona)`, persona present and active; raises `ScoringAuthorityLost(reason)` with `reason` in `initiator_not_admin | initiator_inactive | viewer_not_permitted | persona_inactive | persona_missing | binding_mismatch | session_closed`; `is_scoring_runner(email: str | None) -> bool`; `is_scoring_caller(user) -> bool`.
- Phase 3 does not check run status. Phase 4 checks `cancelled` before each attempt and kills and archives the attempt's session on cancel, so the next request under that token fails with `session_closed`.
- `app/auth/system_users.py`: `BRAIN_SCORE_RUNNER_USER_EMAIL`, `ensure_brain_score_runner_user() -> dict`, called at startup next to `ensure_memory_check_runner_user`.
- `app/chat/headless.py`: `run_one_shot(..., scoring: ScoringBinding | None = None)`. With `scoring` set: `user_email` must be the runner; the session is owned by the runner and bound per spec §3 step 1; it always takes the sandbox path, and the in-process tool runtime (`app/chat/tool_runtime.py`) refuses a scoring binding (`ValueError("scoring_requires_sandbox")`); it revalidates before `create_session` and before the message; it uses a fresh workspace; every request carries the read actor and the read-only capability. Its `finally` kills the live session, drops the MCP token and purges the workspace; it does not archive the row (Phase 4 reads the messages, then archives).
- The agent: the persona's own default agent, which must be passthrough (`agent_is_passthrough`, every mode `'all'`) and owned by the persona, or `agent_id=None`. Anything else is refused at mint with `401 scoring_agent_not_passthrough`.
- Phase 3 ships with no caller of `scoring=`; Phase 4 is the first caller. Phase 3 proves the boundary with its own security tests.

### Phase 4 names other phases read

- `app/chat/default_agent.py`: `default_agent_id(owner_user_id: str) -> str` (moved from `app/api/chat.py:461`).
- `src/brain_score/plan.py`: `DEFAULT_ATTEMPT_USD = Decimal("0.43")`; `persona_agent_blocked(persona_user_id: str) -> str | None` (a readable reason when the persona's default agent is narrowed); `estimate_plan(set_id, slot_count) -> tuple[Decimal, Decimal]` (per answer, total).
- Phase 2 returns `null` for `cost.next_estimate_usd`, `cost.next_answers`, `cost.per_answer_usd` and `personas[].run_blocked_reason`; Phase 4 fills them from `plan.py`.

### REST contract (Phase 2 builds authoring; Phase 4 builds runs; Phase 5 consumes)

All under `/api/admin/brain-score`, `require_admin`, kill switch `brain_score` checked (off: `404 brain_score_disabled` on every route), audit posture declared, typed 501 on a DuckDB instance. Every route has a `response_model` named `BrainScore…Out`; each phase regenerates `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`. New lists return `{data, has_more, next_cursor}`.

**Errors.** A refusal tied to an input field is FastAPI's 422 shape: `{"detail": [{"loc": ["body", <field>, …], "msg": <readable message>, "type": <code>}]}`. A per-person expected answer is field `per_persona.<persona_id>`, sent as `loc: ["body", "per_persona", "<persona_id>"]`. Every other refusal is `{"detail": {"error": <code>, "message": <readable>, "persona_id"?: str}}`. No exception text in a body.

**Content policy.** Content fields are `expected_text`, `checks`, `checks_summary`, history rows, `answer`, `leaked`, `transcript`, `tools`, `drift`, `diagnosis`, `from_answer`, `to_answer`. When `visible_fields(caller, persona)` is false they are omitted (not nulled) and the item carries `"content_hidden": true`.

Authoring (Phase 2):

- `GET /summary` → `BrainScoreSummaryOut | null`: `{set_id, title, score, change, needs_attention: {leaks, open_drifts}}` for the pinned set (the Brain menu line).
- `GET /sets?archived=false` → envelope of `BrainScoreSetRowOut`: `{id, title, question_count, persona_count, score, change, complete, access: [correct, total] | null, needs_attention: {leaks, open_drifts, incomplete}, last_run_at, last_run_cost_usd, pinned, archived_at}`. `access` is set whenever the newest run has refuse pairs, so a set without a score still shows its Access line.
- `POST /sets` `{title}` → 201 `BrainScoreSetOut`. `PATCH /sets/{id}` `{title?}`. `POST /sets/{id}/archive`, `POST /sets/{id}/unarchive`, `POST /sets/{id}/pin` → `BrainScoreSetOut`. An archived set refuses edits, pin and runs with `409 set_archived`.
- `GET /sets/{id}` → `BrainScoreSetDetailOut`: `{set, questions: [{id, position, question, repeats, trusted_path: {kind, id, name} | null, expectations: [{persona_id, version, expected_text?, checks_summary?, content_hidden?}]}], personas: [{id, user_id, label, reach_note, may_view: bool, run_blocked_reason: str | null}], cost: {next_estimate_usd, next_answers, per_answer_usd, budget_usd, last_run_usd, month_usd}, runs: [BrainScoreRunOut]}` (newest 20 runs).
- `BrainScoreRunOut` = `{id, set_id, status, stop_reason, score, change, complete, coverage: {done, planned}, leaks, open_drifts, cost_usd, budget_usd, estimate_usd, started_at, finished_at, started_by, started_by_name}`. `coverage` counts answers (slots) and is updated after every attempt. Phase 2 builds it from the run row; Phase 4 returns the same model.
- `POST /sets/{id}/questions` `{question, expected_text?, per_persona?: {persona_id: text}, persona_ids, trusted_path?: {kind: "certified_query" | "metric", id}, repeats?: 1–5}` → 201 `BrainScoreQuestionOut` with each visible persona's `checks_summary`; 422 at `expected_text` or `per_persona.<persona_id>` on `NoCheckableClaim`. `PATCH /questions/{id}` same body plus `versions: {persona_id: int}`. A persona the caller may not view as stays in `persona_ids`, is never in `per_persona`, and its expectation is left untouched: not overwritten by `expected_text`, not removed. `DELETE /questions/{id}` → 204. `POST /sets/{id}/questions/reorder` `{ids}` → 204.
- `POST /sets/{id}/personas` `{user_id, label?}` → 201 `BrainScorePersonaOut` (403 `persona_not_permitted` unless `may_use_persona`; human credential). `DELETE /personas/{id}` → 204.
- `GET /people?q=` → envelope of `{user_id, name, email}`: active people the caller may view as (`may_use_persona`), at most 20 (the web persona picker).
- `GET /definitions?q=` → envelope of `{kind, id, name}`: certified queries and approved metrics by display name (the "Should use" picker).

Runs (Phase 4):

- `POST /sets/{id}/runs` `{confirm?: bool, budget_usd?, idempotency_key?, persona_ids?: list[str]}` (human credential). Without confirm → 200 `BrainScoreRunPlanOut` `{answers, questions, people, estimate_usd, per_answer_usd, budget_usd, blocked_personas: [{persona_id, label, code: "may_not_view" | "agent_narrowed" | "persona_inactive", reason}]}`. With confirm → 202 `BrainScoreRunStartedOut` `{run_id, job_id, deduped}`. Blocked personas are left out; `422 nothing_to_run` when none remain; `409 run_in_progress` while another run of the set is queued or running.
- `GET /sets/{id}/runs?limit=&cursor=` → envelope of `BrainScoreRunOut`.
- `GET /runs/{id}` → `BrainScoreRunDetailOut` `{run: BrainScoreRunOut, breakdown, grid: [{question_id, persona_id, attempt_id, grade, path, leak, change: "worse" | "better" | null, status: "waiting" | "running" | "done" | "error" | "skipped"}]}`; one cell per pair, `attempt_id` of repeat 0, `grade` from `aggregate_repeats`. `POST /runs/{id}/cancel` → `BrainScoreRunCancelOut` `{run_id, status, cancelled}`.
- `GET /attempts/{id}` → `BrainScoreAttemptOut` `{id, run_id, question_id, persona_id, repeat_index, status, answer_grade, original_answer_grade, path_grade, points, leak, steps, cost_usd, drift_state, expectation_version, review_proposal_id, error, content_hidden?, expected_text?, answer?, leaked?: [str], transcript?, tools?, drift?, diagnosis?}`. `expectation_version` is the version the attempt was graded against. `transcript` is a list in the `TranscriptEvent` shape of `web/src/patterns/transcript.ts` (text, tool use, tool result), at most 200 messages, `null` once retention removed them. `diagnosis` is `{gap_kind, explanation, suggested_fix, confidence}`. `drift` is Phase 1's drift JSON plus `definition_name`.
- `POST /attempts/{id}/drift` `{action: "confirm" | "reject", expectation_version}` → `BrainScoreDriftDecisionOut` `{attempt_id, drift_state, answer_grade}`. `POST /attempts/{id}/review` → `BrainScoreReviewOut` `{proposal_id}`.
- `GET /compare?run=A&against=B` → `BrainScoreCompareOut` `{comparable: bool, run, against, changes: [{question_id, persona_id, from, to, from_answer?, to_answer?, content_hidden?}]}`.

### CLI contract (`cli/commands/brain_score.py`, group `brain-score`)

Phase 2: `sets list [--archived]|show|create|rename|archive|unarchive|pin`, `questions add|edit|remove|reorder` (`--expected TEXT`, `--per-person PERSONA=TEXT`, `--asked-as`, `--should-use NAME`, `--repeats N`), `personas add|remove`. Phase 4: `run <set> [--persona] [--budget] [--yes]`, `runs list|show|cancel`, `compare <run> [--against <run>]`, `drift confirm|reject <attempt> --version INT`. Run exit codes: 0 complete and clean, 1 leak, 2 incomplete or not comparable; 2 is also Typer's usage-error code, and the help text and user docs say both. Authoring commands exit 1 on a refused request.

### MCP contract (Phase 4)

Read-only: `brain_score_sets_list`, `brain_score_run_show`, `brain_score_compare`, hidden while `brain_score` is off. Authoring, start and cancel are documented exemptions.

## Review Focus

1. **Authority lost mid-run** — the initiator is demoted, loses Transcript access, or the persona is deactivated while a run is going: the next attempt does not start and the run ends `stopped_authority` (Phase 3 test, Phase 4 wiring test).
2. **Expected text a person actually writes** — "about 9.6 mil. Kč", "1 397k", "31 496 540 Kč, not 62 993 081", or text with no figure at all: derivation yields sensible values and tolerance, and text with nothing checkable is refused with a readable message at the field (Phase 1 tests, Phase 5 test for the field).
3. **Answers that state the right numbers for the wrong things or leak inside a refusal** — swapped labels and "I can't share it. It is 27%." grade wrong and leak (Phase 1 tests).
4. **A double click on Run** — two confirms with one idempotency key create one run and one job (Phase 4 test).
5. **An admin without view-as rights** reading a set, a run, an attempt, a compare, the CLI or MCP output, or the live chat tail of a runner session sees no content field anywhere (Phase 2 and 4 tests; Phase 3 for the chat tail; Phase 5 for the panel).
