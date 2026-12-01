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
| 2. Data, authoring REST and CLI, kill switch | `02-data-authoring.md` | — | `mj/brain-score-data` |
| 3. Persona identity (security boundary) | `03-identity.md` | — | `mj/brain-score-identity` |
| 4. Run job, score, drift, diagnosis, run REST/CLI/MCP | `04-runs.md` | 1, 2, 3 | `mj/brain-score-runs` |
| 5. Web pages, user docs, glossary | `05-web.md` | 2; 4's REST contract below | `mj/brain-score-web` |

Phases 1, 2 and 3 run in parallel. Phase 5 builds against the REST contract below and lands after 4. Each phase is its own worktree under `.claude/worktrees/<name>`, its own PR, ready (not draft) once its lane passes, with auto-merge armed per `CLAUDE.md` → *Landing a PR*. Phase 1 also carries this plan and the spec into the repo.

## Global Constraints

- Repo rules in `CLAUDE.md` apply to every task; the ones this feature touches most: 2 (no comments in code), 3 (one `changelog.d/<slug>.md` per user-visible PR), 4 (Postgres-only app state, Alembic revision, `*_repo()` factory), 5 (settings are `instance.yaml` keys read per call, no env vars), 7 (every route has an explicit authorization policy and audit posture), 8 (REST × CLI × MCP parity, docs), 11 (React archetypes from `web/src/patterns/`), 13 (tests are the exception), 17 (glossary), 19 (kill switch), 21 (nothing blocking on the event loop).
- **Tests (rule 13 overrides the TDD default of the plan template).** Verify by running. New tests only for: the grader (port the existing `tests/test_eval_client_set.py` cases from branch `origin/mj/finance-eval-k83-dataset-b4c9d1` plus the review cases in spec §5), the persona authority boundary (security exception), and basic coverage of each new feature. API tests use `shared_app` / `seeded_app`. Each phase plan names its tests and why each is allowed.
- No customer names, no real question sets or answers in the repo. Example data is fictional.
- Next Alembic revision number: `0705` (check `migrations/versions/` at build time and take the next free number).
- Kill switch: `brain_score`, `purpose="kill"`, default on, in `app/switches.py`, with its `docs/feature-flags.md` row and RC sweep entry.
- Settings (`instance.yaml`, `docs/CONFIGURATION.md`): `brain_score.weights` (default `{trusted: 1.0, sourced: 0.75, improvised: 0.5, wrong: 0.0}`), `brain_score.default_budget_usd` (15.0), `brain_score.parallel_attempts` (2, range 1–4), `brain_score.attempt_timeout_s` (600).
- LLM workload name: `brain_score` (add to `WORKLOADS` in `src/observability/llm_context.py`), light route from `ai.routes`.
- System user: `brain-score-runner@system.local`.
- Glossary terms: Brain Score, Brain Score set, Persona (scoring), Expected answer, Answer changed, Leak, Asked back.

## Shared contracts

Phases must use exactly these names. A phase that finds one impossible stops and asks the coordinating session; it does not rename.

### `src/brain_score/types.py` (Phase 1 creates, everyone imports)

- `ExpectedValue(label: str, value: Decimal, unit: str | None, period: str | None, tolerance: Decimal)` — frozen dataclass.
- `Checks(outcome: Literal["answer", "refuse"], kind: str, values: list[ExpectedValue], known_wrong: list[ExpectedValue], forbidden: list[str], statements: list[str])` — frozen; `to_json() -> dict`, `Checks.from_json(dict) -> Checks`.
- `DerivedChecks(checks: Checks, summary: str)`.
- `AnswerGradeName = Literal["right", "wrong", "asked_back", "correctly_refused", "leak", "needs_review", "incomplete"]`.
- `AnswerGrade(grade: AnswerGradeName, detail: dict)`.
- `PathGradeName = Literal["trusted", "sourced", "improvised", "none"]`.
- `PathGrade(grade: PathGradeName, evidence: dict)`.
- `ToolResult(name: str, args: dict, ok: bool, result_text: str, ids: dict[str, str])` — one tool call and its result from the trace; `ids` holds `certified_query_id`, `metric_id`, `definition_hash` when present.
- `Weights(trusted: float, sourced: float, improvised: float, wrong: float)`.
- `PairResult(question_id: str, persona_id: str, outcome: Literal["answer", "refuse"], points: float | None, answer_grade: AnswerGradeName | Literal["changed", "error", "skipped_budget"], path_grade: PathGradeName, leak: bool, steps: int, cost_usd: Decimal)` — repeats already aggregated.
- `Breakdown(score: int | None, complete: bool, coverage: tuple[int, int], right: tuple[int, int], trusted: tuple[int, int], access: tuple[int, int], leaks: int, median_steps: float | None, cost_usd: Decimal, cost_per_answer_usd: Decimal | None, comparable_to: str | None, change: int | None, regressions: list[tuple[str, str]], fixes: list[tuple[str, str]])`.

### Phase 1 functions

- `src/brain_score/checks.py`: `derive_checks(question: str, expected_text: str) -> DerivedChecks`; raises `NoCheckableClaim(message: str)`.
- `src/brain_score/grading/answer.py`: `grade_answer(answer: str, checks: Checks, expected_text: str, *, judge: Judge) -> AnswerGrade`.
- `src/brain_score/grading/path.py`: `classify_path(trace: list[ToolResult], answer: str, checks: Checks, trusted_path: dict | None, current_definition_hashes: Mapping[str, str]) -> PathGrade`.
- `src/brain_score/grading/judge.py`: `class Judge(Protocol): def compare(self, *, question: str, expected_text: str, answer: str) -> JudgeVerdict`; `JudgeVerdict(same: bool | None, claims: list[tuple[str, bool]], reason: str)`; `LlmJudge` implements it on the server LLM client under workload `brain_score`.
- `src/brain_score/score.py`: `aggregate_repeats(attempts: list[dict]) -> list[PairResult]`; `compute_breakdown(pairs: list[PairResult], weights: Weights, *, planned_pairs: int, previous: Breakdown | None, previous_plan_hash: str | None, plan_hash: str) -> Breakdown`.
- `src/brain_score/drift.py`: `detect_drift(trace: list[ToolResult], answer: str, checks: Checks, last_right: dict | None) -> dict | None` (returns the `drift` JSON of spec §2 or `None`).

### Phase 2: tables and repository

Tables exactly as spec Part 2 §2, plus `brain_score_sets.pinned boolean not null default false` (at most one pinned per instance, enforced by a partial unique index). `brain_score_expectations` holds `expected_text`, `checks`, `checks_summary`, `version`.

`src/repositories/brain_score_pg.py`: `class BrainScoreRepository`, factory `brain_score_repo()` in `src/repositories/__init__.py`. Methods (all sync; callers offload from the event loop):

- sets: `create_set(title, created_by) -> dict`, `get_set(set_id) -> dict | None`, `list_sets() -> list[dict]`, `update_set(set_id, **fields) -> dict`, `archive_set(set_id) -> None`, `pin_set(set_id) -> None`, `pinned_set() -> dict | None`
- questions: `add_question(set_id, question, trusted_path, position=None) -> dict`, `update_question(question_id, **fields) -> dict`, `reorder_questions(set_id, ordered_ids) -> None`, `archive_question(question_id) -> None`, `list_questions(set_id) -> list[dict]`
- personas: `add_persona(set_id, user_id, label, reach_note) -> dict`, `remove_persona(persona_id) -> None`, `list_personas(set_id) -> list[dict]`
- expectations: `upsert_expectation(question_id, persona_id, expected_text, checks: dict, checks_summary, changed_by, reason, expected_version: int | None) -> dict` (writes history; raises `StaleExpectation` on version mismatch), `remove_expectation(question_id, persona_id) -> None`, `list_expectations(set_id) -> list[dict]`, `expectation_history(expectation_id) -> list[dict]`
- runs (Phase 2 creates the tables and these methods; Phase 4 uses them): `create_run(set_id, started_by, started_by_token_kind, plan: dict, plan_hash, estimate_usd, budget_usd, idempotency_key, agnes_version) -> tuple[dict, bool]` (bool: created), `get_run(run_id)`, `list_runs(set_id, limit=20)`, `set_run_status(run_id, status, **fields)`, `reserve(run_id, usd: Decimal) -> bool` (atomic, false if over budget), `settle(run_id, reserved: Decimal, actual: Decimal) -> None`
- attempts: `create_slots(run_id, slots: list[tuple[question_id, persona_id, repeat_index]]) -> None`, `claim_next_slot(run_id, persona_id) -> dict | None` (`FOR UPDATE SKIP LOCKED`), `record_attempt(attempt_id, **fields) -> None`, `get_attempt(attempt_id)`, `list_attempts(run_id)`, `last_right_attempt(question_id, persona_id) -> dict | None`, `set_drift_state(attempt_id, state, decided_by) -> None`

### Phase 2: access helper (used by 2, 4, 5)

`src/brain_score/access.py`:
- `may_use_persona(caller_user_id: str, persona_user_id: str) -> bool` — the view-as rule: caller is admin with Transcript access, `viewer_still_permitted(caller, persona)`, persona active.
- `visible_fields(caller_user_id: str, persona_user_id: str) -> bool` — same rule; every content field (spec §7 "One content policy") is dropped from a response when false.
- `require_human_credential(user: dict) -> None` — refuses agent, service-account and sandbox tokens with 403.

### Phase 3: identity

- `app/auth/scoring_identity.py`: `ScoringBinding(run_id: str, attempt_id: str, initiator_user_id: str, acting_user_id: str)` frozen dataclass; claim key `"brain_score"`; `binding_from_claims(claims: dict) -> ScoringBinding | None`; `revalidate(binding: ScoringBinding) -> None` (raises `ScoringAuthorityLost`); `is_scoring_runner(email: str) -> bool`.
- `app/auth/system_users.py`: `ensure_brain_score_runner_user() -> dict`, called at startup next to `ensure_memory_check_runner_user`.
- `app/chat/headless.py`: `run_one_shot(..., scoring: ScoringBinding | None = None)`; with `scoring` set the session is owned by the runner, bound per spec §3 step 1, uses a fresh workspace, and every request carries the read actor and read-only capability.
- Phase 3 ships with no caller of `scoring=`; Phase 4 is the first caller. Phase 3 proves the boundary with its own security tests.

### REST contract (Phase 2 builds authoring; Phase 4 builds runs; Phase 5 consumes)

All under `/api/admin/brain-score`, `require_admin`, kill switch checked, audit posture declared. Content fields are omitted (not nulled) when `visible_fields` is false, and the item carries `"content_hidden": true`.

- `GET /summary` → `{set_id, title, score, change, needs_attention: {leaks, open_drifts}}` or `null` (the Brain menu line).
- `GET /sets` → `[{id, title, question_count, persona_count, score, change, complete, needs_attention: {leaks, open_drifts, incomplete}, last_run_at, last_run_cost_usd, pinned}]`.
- `POST /sets` `{title}` → set. `PATCH /sets/{id}` `{title?}`. `POST /sets/{id}/archive`. `POST /sets/{id}/pin`.
- `GET /sets/{id}` → `{set, questions: [{id, position, question, trusted_path: {kind, id, name} | null, expectations: [{persona_id, expected_text?, checks_summary?, version, content_hidden?}]}], personas: [{id, user_id, label, reach_note, may_view: bool}], cost: {next_estimate_usd, budget_usd, last_run_usd, month_usd}, runs: [{id, started_at, status, score, change, cost_usd, coverage}]}`.
- `POST /sets/{id}/questions` `{question, expected_text?, per_persona?: {persona_id: text}, persona_ids, trusted_path?: {kind: "certified_query" | "metric", id}}` → question with `checks_summary` per persona; `422 {field: "expected_text", message}` when `NoCheckableClaim`. `PATCH /questions/{id}` same body plus `versions: {persona_id: int}`. `DELETE /questions/{id}`. `POST /sets/{id}/questions/reorder` `{ids}`.
- `POST /sets/{id}/personas` `{user_id, label?}` (403 unless `may_use_persona`). `DELETE /personas/{id}`.
- `GET /definitions?q=` → `[{kind, id, name}]` certified queries and approved metrics by display name (for the "Should use" picker).
- `POST /sets/{id}/runs` `{confirm?: bool, budget_usd?, idempotency_key?}` → without confirm `200 {answers, estimate_usd, budget_usd, blocked_personas: [{persona_id, reason}]}`; with confirm `202 {run_id, job_id}`.
- `GET /runs/{id}` → `{run, breakdown, grid: [{question_id, persona_id, attempt_id, grade, path, leak, change: "worse" | "better" | null, status}]}`. `POST /runs/{id}/cancel`.
- `GET /attempts/{id}` → `{attempt fields per spec §2, expected_text?, answer?, transcript?, drift?, diagnosis?, tools?, content_hidden?}`.
- `POST /attempts/{id}/drift` `{action: "confirm" | "reject", expectation_version}`. `POST /attempts/{id}/review` → `{proposal_id}`.
- `GET /compare?run=A&against=B` → `{comparable: bool, changes: [{question_id, persona_id, from, to}]}`.

### CLI contract (`cli/commands/brain_score.py`, group `brain-score`)

Phase 2: `sets list|show|create|rename|archive|pin`, `questions add|edit|remove` (`--expected TEXT`, `--per-person PERSONA=TEXT`, `--asked-as`, `--should-use NAME`), `personas add|remove`. Phase 4: `run <set> [--persona] [--budget] [--yes]`, `runs list|show|cancel`, `compare <run> [--against <run>]`, `drift confirm|reject <attempt>`. Exit codes: 0 complete and clean, 1 leak, 2 incomplete or not comparable.

### MCP contract (Phase 4)

Read-only: `brain_score_sets_list`, `brain_score_run_show`, `brain_score_compare`. Authoring, start and cancel are documented exemptions.

## Review Focus

1. **Authority lost mid-run** — the initiator is demoted, loses Transcript access, or the persona is deactivated while a run is going: the next attempt does not start and the run ends `stopped_authority` (Phase 3 test, Phase 4 wiring test).
2. **Expected text a person actually writes** — "about 9.6 mil. Kč", "1 397k", "31 496 540 Kč, not 62 993 081", or text with no figure at all: derivation yields sensible values and tolerance, and text with nothing checkable is refused with a readable message at the field (Phase 1 tests).
3. **Answers that state the right numbers for the wrong things or leak inside a refusal** — swapped labels and "I can't share it. It is 27%." grade wrong and leak (Phase 1 tests).
4. **A double click on Run** — two confirms with one idempotency key create one run and one job (Phase 4 test).
5. **An admin without view-as rights** reading a set, a run, an attempt, a compare, the CLI or MCP output, or the live chat tail of a runner session sees no content field anywhere (Phase 2 and 4 tests; Phase 3 for the chat tail).
