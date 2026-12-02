# Session sensitivity with swappable classifiers — Implementation Plan (part 1: client sessions)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rate every Claude Code / Codex / telemetry session ("analyst" source) through a swappable provider (built-in or customer HTTP), show only the rated part under its decision, erase after the session ends, and let people see ratings and backfill.

**Architecture:** A new package `src/session_sensitivity/` holds the provider contract, the two providers, event normalisation and the policy. A periodic worker job rates due sessions and stores the result in `session_classification` (extended) plus a per-chunk table. One visibility helper in `app/auth/session_sensitivity.py` decides what every reader may show. Scoring leaves the session analysis call.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy + Alembic (Postgres only), the job worker (`app/worker`), `connectors/llm` routed extractors, `src/net/ssrf_safe_client.py`, React (`web/`), Typer CLI, MCP foundation tools.

**Spec:** `docs/superpowers/specs/2026-11-18-session-sensitivity-providers-design.md`

Part 2 (separate plan, after this one lands): wire web chat, Slack, Telegram and agent runs into the same pipeline (content type `chat` / `agent_run`, participants rule, chat erase path).

## Global Constraints

- Rollout switch `session_sensitivity` (exists) gates everything; with it off nothing changes (`CLAUDE.md` rule 19).
- No customer name, vendor or model name in any shipped file (`CLAUDE.md` rule 9). Built-in questions are generic.
- Postgres-only app state; schema changes are new Alembic revisions on the current head (do not edit `0595_session_classification` / `0596_session_owner_restricted`; dev images may have applied them). Run `scripts/dev/renumber_migration.py` after every merge of main.
- Configuration is live `instance.yaml` keys under `session_analysis.sensitivity`; the HTTP provider token is the vault row `session_sensitivity/provider/api_key`. No new environment variables.
- Every new route: explicit auth, audit posture (`src/audit_posture.py`), REST × CLI × MCP or a reasoned `_EXEMPT` (`tests/test_documentation_api_triple_surface.py`), `docs/api-reference.md`, `make update-openapi-snapshot`.
- No comments in code; changelog fragment `changelog.d/7110-session-sensitivity-scores.md` (update, not a new one); `GLOSSARY.md` for new user-visible words ("provider", "rating", "checked part").
- Defaults (spec): `seal_chars: 8000`, `tail_after_minutes: 60`, `quiet_minutes: 30`, `min_tail_chars: 500`, `erase_hold_days: 7`, `error_after_attempts: 24`, `owner_reads_restricted: true`, HTTP `timeout_s: 120`, `retries: 5`, actions `{personal: erase, pii_high: erase, mnpi: restrict}`, unknown category with `yes` → `restrict`.
- Verify by running (`verify-agnes-app`, real auth, personas); tests only for new behaviour.

## Review Focus

1. A provider answers `ok` but covers fewer events than sent, or a key that is not in the request — nothing past the last known covered event may show.
2. An upload merges into a telemetry session and rewrites an event inside the checked part — the visible part must shrink to the last unchanged event until re-rated.
3. A session resumes after its erase was scheduled but before it ran — the erase must not run; after it ran, new content is a fresh rating and nothing erased reappears.
4. The HTTP provider host is not on the allowlist, resolves to a private address, or redirects — the call fails as `error`, nothing opens.
5. A secret (`sk-…`, `ghp_…`, `xox?-…`, JWT) in a prompt or tool output is masked before it leaves Agnes.

Each line has its test in the owning task (Tasks 3, 4, 6, 8, 9).

---

### Task 1: Take scoring out of the session analysis call

**Files:**
- Modify (back to `origin/main`): `src/session_analysis/extract.py`, `src/session_analysis/record.py`, `src/session_analysis/prompt.py`, `src/corporate_memory/capture.py`, `services/session_processors/facets_store.py`
- Modify: `services/session_processors/facets.py` (drop `store_classification`, `_store_classification`, `_unclassified`, the `sensitivity` constructor arg; keep capture only when `sensitivity_decision(thread_id) == "normal"`)
- Delete: `src/session_analysis/sensitivity.py` parts used only by the prompt (`sensitivity_section`, `sensitivity_property`, `parse_sensitivity`, `Sensitivity`); keep nothing the policy needs (moves in Task 5)
- Test: `tests/session_analysis/test_sensitivity.py` (remove prompt/parse tests), `tests/test_admin_session_analysis_api.py` (fakes drop `sensitivity`)

**Interfaces:**
- Produces: `facets_prompt_version(*, knowledge_signals, personal_signals=False) -> int` exactly as on main (no offset).
- Consumes: `session_classification_repo().effective_decisions("analyst", [thread_id])` from Task 2.

- [ ] Step 1: `git checkout origin/main -- <the five files>`; remove the scoring hooks in `facets.py`.
- [ ] Step 2: Run `pytest tests/session_analysis tests/test_admin_session_analysis_api.py tests/corporate_memory -q` — PASS.
- [ ] Step 3: Commit `Take sensitivity scoring out of the session analysis call`.

### Task 2: Storage for ratings, chunks and history

**Files:**
- Create: `migrations/versions/<next>_session_sensitivity_ratings.py` (+ `migrations/shipped/` marker, `shipped_revision_ids.txt`, `migrations/HEAD`)
- Modify: `src/models/session_classification.py`, `src/repositories/session_classification_pg.py`
- Create: `src/models/session_classification_chunk.py`
- Test: `tests/db_pg/test_session_classification_pg.py`

**Interfaces (produces):**
- Columns added to `session_classification`: `provider text`, `status text` (`pending|ok|error`), `attempts int default 0`, `error text`, `error_mark bool default false`, `categories jsonb default '{}'` (`{name: {score: float, decision: "yes"|"no"}}`), `extras jsonb default '{}'`, `versions jsonb default '{}'`, `checked jsonb default '[]'` (ordered `[[event_key, sha256], …]`), `checked_chars int default 0`, `rated_at timestamptz`, `last_event_at timestamptz`, `erase_due_at timestamptz`. `decision` check widens to `pending|normal|restrict|erase` (map `restricted`→`restrict`, `not_saved`→`erase` in the upgrade). Drop `scores`, `reasons`, `prompt_version` in the upgrade.
- Table `session_classification_chunks(source, thread_id, idx, sha256, chars, details jsonb, rated_at)`, PK `(source, thread_id, idx)`.
- Table `session_sensitivity_state(key text primary key, value jsonb, updated_at timestamptz)`; key `enabled_since` holds the first time the job ran with the switch on. Repo: `enabled_since() -> datetime` (sets it to now on first call).
- Table `session_classification_history` (append-only copy of a row before each re-rating: `source, thread_id, rated_at, provider, status, categories, versions, decision`).
- Repo methods:
  - `save_rating(source, thread_id, *, user_id, provider, status, error, categories, extras, versions, checked, checked_chars, decision, last_event_at, chunks) -> None` — copies the old row to history, replaces chunks, resets `attempts` on `ok`.
  - `record_error(source, thread_id, *, user_id, provider, error, error_after) -> int` — increments `attempts`, sets `error_mark` when `attempts >= error_after`, returns attempts.
  - `chunk_details(source, thread_id) -> list[dict]`
  - `due_candidates(limit) -> list[dict]` (rows plus sessions with no row; see Task 7)
  - `set_erase_due(source, thread_id, at: datetime | None) -> None`
  - `drop_provider_details(source, thread_id) -> None` (chunks' `details`, `extras`)
  - Keep: `effective_decisions`, `held_back`, `set_override`, `set_owner_restricted`, `due_for_purge` (now: `decision='erase' and erase_due_at <= now`), `mark_purged`, `report`.

- [ ] Step 1: Write `test_save_rating_keeps_history_and_replaces_chunks` (save twice → 1 history row, chunks of the second call only) and `test_record_error_sets_the_mark_at_the_limit` (`error_after=3`: third call returns 3, `error_mark` true).
- [ ] Step 2: Run `pytest tests/db_pg/test_session_classification_pg.py -q` — FAIL.
- [ ] Step 3: Migration, models, repo methods.
- [ ] Step 4: Run the test file plus `tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_roundtrip.py -q` — PASS.
- [ ] Step 5: Commit `Store sensitivity ratings, chunks and their history`.

### Task 3: Session events for rating

**Files:**
- Create: `src/session_sensitivity/__init__.py`, `src/session_sensitivity/events.py`
- Test: `tests/session_sensitivity/test_events.py`

**Interfaces (produces):**
```python
@dataclass(frozen=True)
class SessionEvent:
    key: str            # store event_key, or "f:<uuid>:<block>" for a file-only session
    role: str           # user | assistant | tool_call | tool_result | summary
    text: str           # full, secrets masked
    at: datetime | None
    sha256: str         # of f"{role}\n{text}"

def session_events(thread_id: str, user_id: str | None) -> tuple[list[SessionEvent], list[str]]
    # (events in store order, raw JSONL lines when an uploaded file exists, else [])
def mask_secrets(text: str) -> str
```
- Store sessions: `client_sessions_repo().find(...)` / `find_by_legacy_key(...)` then `.events(session_id)`; kinds `prompt→user`, `response→assistant`, `tool_call→tool_call` (`"<tool_name> <json input>"`), `tool_result→tool_result`, `thinking` skipped, `usage`/`error` skipped. File-only sessions: parse the stored JSONL with the rules of the spec's rendering (skip sidechain lines, strip `<system-reminder>`, `<user-prompt-submit-hook>`, `<local-command-caveat>` blocks, one event per content block).
- `mask_secrets`: `sk-[A-Za-z0-9_\-]{12,}`, JWT, `ghp_[A-Za-z0-9]{20,}`, `xox[abprs]-[A-Za-z0-9-]{10,}` → `<secret>`.

- [ ] Step 1: Tests: `test_tool_output_is_kept_in_full` (a 20,000-char tool result comes back whole), `test_secrets_are_masked` (each of the four patterns → `<secret>`), `test_injected_blocks_are_stripped`, `test_sha_changes_when_text_changes`.
- [ ] Step 2: Run — FAIL. Step 3: implement. Step 4: Run — PASS. Step 5: Commit `Normalise session events for sensitivity rating`.

### Task 4: Provider contract and the HTTP provider

**Files:**
- Create: `src/session_sensitivity/contract.py`, `src/session_sensitivity/http_provider.py`
- Create: `app/api/admin_sensitivity_provider_key.py` (GET status / PUT / DELETE `/api/admin/session-analysis/sensitivity/provider-key`), `cli/commands/admin_sensitivity_key.py` (`agnes admin sensitivity-key status|set|clear`)
- Modify: `app/main.py`, `cli/main.py`, `src/audit_posture.py`, `src/audit_events.py`, `docs/api-reference.md`, `tests/test_documentation_api_triple_surface.py`
- Test: `tests/session_sensitivity/test_contract.py`, `tests/session_sensitivity/test_http_provider.py`

**Interfaces (produces):**
```python
CONTRACT_VERSION = 1
@dataclass(frozen=True)
class CategoryResult: score: float; decision: Literal["yes", "no"]
@dataclass(frozen=True)
class ChunkRecord: index: int; sha256: str; chars: int; details: dict
@dataclass(frozen=True)
class Rating:
    status: Literal["ok", "error"]; error: str | None
    covered_through_key: str | None
    categories: dict[str, CategoryResult]; extras: dict; versions: dict; chunks: list[ChunkRecord]
class Provider(Protocol):
    name: str
    def rate(self, *, content_id: str, source: str, events: list[SessionEvent], raw_lines: list[str], previous: list[ChunkRecord]) -> Rating: ...
def build_request(...) -> dict          # the JSON in the spec; events carry "position" and "key"
def validate_response(payload: object, events: list[SessionEvent]) -> Rating
    # error unless: status ok; every category score in [0, 100] and decision yes|no;
    # covered_through_position inside the events sent -> covered_through_key = events[pos].key
class HttpProvider:  # name = "http"
    def __init__(self, url: str, token: Callable[[], str | None], timeout_s: float, retries: int): ...
```
- Transport: `src/net/ssrf_safe_client.build_client(...)` with `private_networks="refuse"`, plus `is_llm_base_url_host_allowed(url)`; retries on 429/5xx/network with 1, 2, 4, 8, 16 s backoff and numeric `retry-after`. Any failure → `Rating(status="error")`, never raises.
- Key route: `require_super_admin` for PUT/DELETE, `require_admin` for GET; posture `sensitivity.provider_key.update` / `.read`. CLI + REST; MCP `_EXEMPT` ("credential writes are never MCP-exposed").

- [ ] Step 1: Tests `test_validate_rejects` parametrised over: missing category decision, score 101, score `"50"`, `null`, NaN, covered position past the events, status error → each `status == "error"`; `test_validate_maps_position_to_key`; `test_http_provider_refuses_host_not_on_allowlist`; `test_http_provider_refuses_private_address`; `test_http_provider_retries_then_errors` (stub transport: 503 ×6 → error, 6 calls).
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS plus `tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py -q`. Step 5: Commit `Add the sensitivity provider contract and the HTTP provider`.

### Task 5: Built-in provider and policy

**Files:**
- Create: `src/session_sensitivity/builtin.py`, `src/session_sensitivity/policy.py`
- Modify: `app/instance_config.py` (`get_session_sensitivity_config()` returns the new config dataclass), `connectors/llm/routing.py` (`CALL_SITE_DEFAULTS["session_analysis/sensitivity"]`), `app/api/admin.py` + `app/api/server_config_layout.py` (registry for the new keys), `config/instance.yaml.example`
- Test: `tests/session_sensitivity/test_builtin.py`, `tests/session_sensitivity/test_policy.py`, `tests/test_llm_routing_call_sites.py` (passes)

**Interfaces (produces):**
```python
@dataclass(frozen=True)
class BuiltinCategory: question: str; threshold: float; aggregate: Literal["max", "share"]
@dataclass(frozen=True)
class SensitivityConfig:
    provider: Literal["builtin", "http"]; http_url: str | None; http_timeout_s: float; http_retries: int
    actions: Mapping[str, Literal["restrict", "erase"]]; erase_hold_days: int; owner_reads_restricted: bool
    seal_chars: int; tail_after_minutes: int; quiet_minutes: int; min_tail_chars: int; error_after_attempts: int
    builtin_categories: Mapping[str, BuiltinCategory]; builtin_questions_version: int
def provider_for(config: SensitivityConfig) -> Provider
def decide(categories: Mapping[str, CategoryResult], actions: Mapping[str, str]) -> Literal["normal", "restrict", "erase"]
def never_looser(previous: str | None, new: str, *, running: bool) -> str   # order pending < normal < restrict < erase
```
- Built-in: chunks of `seal_chars` over `"[role] text"` lines (a line longer than `seal_chars - 40` is split with `"[role, continued] "`); one extractor call per chunk not in `previous` with the same sha256 + model + questions version (`create_routed_extractor("session_analysis", purpose="sensitivity", …).extract_json`), JSON schema `{category: {probability: number}}`; chunk score = probability × 100 rounded to 1 decimal; session score per category = max over chunks, or for `share` the percent of characters in chunks scoring ≥ 50; decision `yes` when score ≥ threshold. Default categories (generic): `mnpi` (max, 70), `personal` (share, 30), `pii_high` (max, 90). `details` per chunk = `{"scores": {...}}`.

- [ ] Step 1: Tests: `test_decide_erase_wins_over_restrict`, `test_decide_unknown_yes_restricts`, `test_never_looser_while_running` (`restrict`→`normal` stays `restrict` when running, becomes `normal` when not), `test_builtin_reuses_previous_chunks` (fake extractor counts calls: second rating of an unchanged session makes 0 calls, a grown session only calls the new chunk), `test_builtin_share_aggregate` (2 of 4 equal chunks personal → 50.0), `test_builtin_error_when_extractor_fails` (exception → `status == "error"`).
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS. Step 5: Commit `Add the built-in sensitivity provider and the decision policy`.

### Task 6: The rating job

**Files:**
- Create: `app/worker/kinds_session_sensitivity.py`
- Modify: `app/worker/kinds.py` (register `session-sensitivity-rate`, LIGHT lane), `services/scheduler/__main__.py` (switch-gated row `every 10m` via `/api/jobs`), `src/audit_posture.py` (`JOB_POSTURE`), `tests/test_worker_kinds.py`, `docs/jobs-classification.md`, `src/repositories/session_classification_pg.py` (`due_candidates`)
- Test: `tests/session_sensitivity/test_rating_job.py` (DB-backed, `tests/db_pg/`)

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces: `run_session_sensitivity(payload: dict) -> dict` (`{"rated": n, "errors": n, "skipped": reason}`); payload may carry `{"from": iso, "to": iso}` for backfill (Task 10).
- Due when (spec): unrated characters ≥ `seal_chars`; or the oldest unrated event older than `tail_after_minutes` and unrated chars ≥ `min_tail_chars`; or last event older than `quiet_minutes` and anything unrated. New sessions only: sessions whose first event is before `enabled_since()` (Task 2) are skipped unless the payload's backfill window covers them.
- Checked part: walk `events` in order while `(key, sha256)` matches the stored `checked` list; the first mismatch truncates it (Review Focus 2). After an `ok` rating, `checked` = events up to `covered_through_key`.
- On `ok`: `decide` → `never_looser` (running = last event newer than `quiet_minutes`) → `save_rating`; `withdraw_held_signals` when not `normal`; `set_erase_due(last_event_at + quiet + erase_hold_days)` when `erase`, else `None`. On `error`: `record_error`.

- [ ] Step 1: Tests with a fake provider: `test_unrated_session_is_rated_and_checked_part_stored`; `test_partial_coverage_never_marks_more_than_covered` (provider covers 3 of 5 events → `checked` has 3); `test_rewritten_event_shrinks_checked_part` (change event 2's text → `checked` keeps event 1, session due at once); `test_error_keeps_previous_rating_and_counts_attempts`; `test_running_session_never_loosens`; `test_sessions_before_switch_on_are_skipped`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS plus `tests/test_audit_nonhttp_posture.py tests/test_worker_kinds.py -q`. Step 5: Commit `Rate due sessions through the configured provider`.

### Task 7: One visibility helper for every reader

**Files:**
- Modify: `app/auth/session_sensitivity.py` (replace `hidden_from` / `denies_restricted_read` with the helper below), `app/api/admin_sessions.py` (list, search snippets, transcript, download), `app/api/admin_user_sessions.py`, `app/api/admin_session_analysis.py`, `src/repositories/session_taxonomy_pg.py` (`not_held_sql`: visible only when `decision='normal'` and the session is fully checked), `services/session_processors/facets.py` (analyse only fully checked `normal` sessions)
- Test: `tests/session_analysis/test_session_visibility.py`, `tests/test_session_sensitivity_routes.py`

**Interfaces (produces):**
```python
@dataclass(frozen=True)
class Visibility:
    kind: Literal["none", "partial", "full"]
    through_key: str | None     # last visible event key when partial
    reason: str                 # "pending" | "restricted" | "erase" | "error" | "unchecked_tail" | "ok"
def visibility(actor: dict, source: str, thread_id: str) -> Visibility
def cut_turns(turns: list[dict], vis: Visibility, keys_of: Callable[[dict], list[str]]) -> list[dict]
```
- Rules (spec table): switch off → full. Owner (the uploader) → full. No `ok` rating → none (super admin too). `normal` → partial up to the last checked key (full when everything is checked). `restrict`/`erase` → full for super admin (mode on), for the owner when `owner_reads_restricted`, else none. `error_mark` → full for super admin only. Reads by a super admin of `restrict`/`erase`/`error` are audited `session_analysis.restricted_read` (existing).
- Readers: transcript and download cut turns after `through_key` and mark `content_hidden_after`; the list shows `sensitivity` and `content_hidden`; search snippets only from visible turns; per-user zip leaves out `none` files and cuts `partial` ones.

- [ ] Step 1: Tests: `test_unrated_session_is_hidden_even_from_a_super_admin`; `test_normal_session_shows_only_the_checked_part` (transcript of a 5-event session with 3 checked → 3 events, `content_hidden_after` set); `test_restricted_session_owner_and_super_admin_only`; `test_mode_off_only_owner`; `test_error_mark_super_admin_only`; `test_switch_off_changes_nothing`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS plus `tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_memory_signals_api_pg.py -q`. Step 5: Commit `Show only the checked part of a session under its decision`.

### Task 8: Erase after the session ends

**Files:**
- Modify: `src/session_sensitivity_purge.py` (select `decision='erase' and erase_due_at <= now`; before erasing, re-read `last_event_at`: newer than the due computation → recompute `erase_due_at`, skip), `src/audit_retention.py` (keep `redecide_stored` only for the built-in provider, now from `chunk_details`), `src/repositories/session_classification_pg.py`
- Test: `tests/db_pg/test_session_classification_pg.py`

**Interfaces:** consumes `drop_provider_details`, `set_erase_due`, `mark_private` path (unchanged).

- [ ] Step 1: Tests: `test_erase_waits_for_the_end_and_the_hold`; `test_resumed_session_moves_the_erase` (Review Focus 3); `test_erase_drops_provider_details_keeps_scores`; `test_threshold_change_redecides_from_chunk_details_builtin_only`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS. Step 5: Commit `Erase only after the session ends and the hold passes`.

### Task 9: Ratings and backfill for people

**Files:**
- Modify/Create: `app/api/admin_session_sensitivity.py` (`GET /ratings`, `POST /backfill/estimate`, `POST /backfill`), `app/api/me_stats.py` or new `app/api/me_session_ratings.py` (`GET /api/me/sessions/ratings`), `cli/commands/session_ratings.py` (`agnes sessions ratings [--all]`, `agnes admin sensitivity-backfill --from --to [--yes]`), `app/api/mcp/foundation_tools.py` (`session_ratings`, `admin_session_sensitivity_backfill_estimate`), `src/audit_posture.py`, `docs/api-reference.md`, `web/src/features/admin-session-analysis/sensitivity.tsx` (Backfill button with `ConfirmAction` + estimate, ratings table with scores), `web/src/features/me-activity/sections.tsx` (scores and rating date for own sessions)
- Test: `tests/test_session_sensitivity_routes.py`, `tests/test_cli_session_ratings.py`, `tests/db_pg/test_endpoints_smoke.py`

**Interfaces:** `RatingOut{thread_id, source, rated_at, provider, status, decision, categories: {name: {score, decision}}, versions}`; own ratings for the caller; all ratings `require_super_admin`; ordinary admins get 403. Backfill estimate `{sessions: int, chunks_estimate: int, estimated_usd: float | None}` (`estimated_usd` from `call_cost_usd` for the built-in provider, `None` for HTTP); backfill run audited `session_analysis.sensitivity_backfill`.

- [ ] Step 1: Tests: `test_owner_sees_own_scores_only`, `test_ordinary_admin_gets_403_on_all_ratings`, `test_backfill_estimate_counts_sessions_in_range`, `test_backfill_run_enqueues_a_job`.
- [ ] Step 2: FAIL. Step 3: implement (+ `make update-openapi-snapshot`, `pnpm --dir web check`). Step 4: PASS. Step 5: Commit `Show ratings to their owners and super admins, add backfill`.

### Task 10: Docs, audit document, verification

**Files:**
- Modify: `docs/session-analysis.md` (Session sensitivity section rewritten: providers, contract v1, triggers, visibility, erase, backfill), `docs/RBAC.md`, `docs/CONFIGURATION.md`, `app/user_docs/privacy-and-your-data.md`, `GLOSSARY.md`, `changelog.d/7110-session-sensitivity-scores.md`
- Create: `docs/session-sensitivity-provider-contract.md` (the contract for customers who build a provider, generic), `docs/session-sensitivity-audit.md` (what is rated, when, data flow, access per decision, errors, reproduction, versions — generic)

- [ ] Step 1: Write the docs; `python3 scripts/verify_syncmap.py` — 0 blocking.
- [ ] Step 2: Local gate: `.venv/bin/pytest tests/ connectors/ --lane smoke -n 4 -q` (known local-only failures: `tests/test_cli.py` help/metrics, timezone test) and `pnpm --dir web check`.
- [ ] Step 3: Live check with `verify-agnes-app` (real auth; personas owner, admin with transcript access, super admin): built-in provider on seeded sessions (short and one > 20,000 chars with MNPI only in a tool result); a local stub HTTP provider (`ws5` verify folder, not shipped) for `ok`, partial coverage, error, and bad-schema answers; a session resumed after an erase was scheduled. Evidence under the run dir.
- [ ] Step 4: Commit `Document session sensitivity providers`; push; `full-ci` label; fix until green; `gh pr ready` after Matyáš confirms.

### Task 11a: Rate chat sessions (web, Slack, Teams, API, agent runs)

**Files:**
- Modify: `src/session_sensitivity/events.py` (`chat_events(chat_id) -> tuple[list[SessionEvent], list[str]]`), `app/worker/kinds_session_sensitivity.py` (second source `chat`), `src/repositories/session_classification_pg.py` (chat candidates, `latest_activity` per source, report counts per source)
- Test: `tests/db_pg/test_session_sensitivity_rating_job.py`, `tests/session_sensitivity/test_events.py`

**Interfaces:**
- Source value `"chat"`; thread id = `chat_sessions.id`; owner = the user of `chat_sessions.user_email`.
- `chat_events(chat_id)`: from `chat_messages` in `(created_at, id)` order (`app/chat/session_export.py` `_list_all_chat_messages`), one event per part: user text `user`, assistant text `assistant`, tool call `tool_call` (`"<name> <json input>"`), tool result `tool_result`, reasoning/thinking `thinking`; key `c:<message_id>:<part index>`; same masking and injected-tag stripping as `session_events`; `raw_lines` = `[]`.
- Candidates: `chat_sessions` rows with `last_message_at >= floor` (or in the backfill window by `last_message_at`), not a channel seat (`channel_thread_id is null`), owner resolvable; `latest_activity("chat", id)` = `last_message_at`. Same triggers, backoff, lock and budget as the analyst source (one job, both sources).
- Out of scope (stated in the PR): collaborative channel threads (`chat_channel_*`), Telegram (stores no conversations).

- [ ] Tests: a web chat with a tool result is rated and its checked part stored; a resumed chat is due again; a channel seat is never a candidate; an edited message (rewritten parts) shrinks the checked part. Commit `Rate chat sessions through the same provider`.

### Task 11b: Chat readers and chat erase

**Files:**
- Modify: `app/auth/session_sensitivity.py` (participants rule for `chat`), `app/api/admin_sessions.py` (chat jsonl files judged as `("chat", chat_id)`), `app/api/admin_chat.py` (tail ticket and websocket), `app/api/agent_runtime.py` + `app/agent_run_access.py` (run transcript for non-participants), `app/api/agent_conversations.py`, `app/api/conversations_export.py`, `app/api/admin_session_analysis.py` (extraction for chat), `src/repositories/session_taxonomy_pg.py` (`not_held_sql` for chat), `src/session_sensitivity_purge.py` + `src/session_purge.py` (chat erase)
- Test: `tests/test_session_sensitivity_routes.py`, `tests/db_pg/test_session_classification_pg.py`

**Rules:**
- Participants (owner, `chat_session_participants`, message `sender_email`s, the agent run's owner and starter) read the chat as today. Everyone else follows the same visibility table as analyst sessions, with the rated-only projection built from `chat_events`.
- The admin live tail of someone else's chat is refused while the switch is on (403 `transcript_pending`): live content is never rated yet.
- Chat erase keeps metadata: message rows stay with roles, timestamps and token usage, `parts`/text are replaced by the placeholder; `chat_turn_outputs` and uploads owned by the chat are deleted; the `chat-<id>.jsonl` export and its sidecar are deleted; facets, signals and proposal evidence for `("chat", id)` are purged; `chat_sessions` row, `agent_runs` metadata and `llm_usage` stay. Runs only after the chat has been quiet for `quiet_minutes` and the hold has passed (same re-check as Task 8).

- [ ] Tests: a plain admin gets only rated text of someone else's chat; a participant gets everything; the admin tail is refused with the switch on; the chat erase keeps usage and removes message text and the export. Commit `Apply sensitivity to chat readers and erase chat content`.

## Self-review notes

- Spec coverage: providers (4, 5), contract (4), triggers (6), checked part and rewrites (6, 7), visibility table (7), erase rules (8), backfill (9), ratings view (9), docs/audit (10), scoring out of the facet call (1), storage and history (2). Chat, Slack, Telegram, agent runs: part 2.
- The spec says "migration rewritten"; this plan adds a revision instead, because remote dev images may have applied 0577/0578 (Global Constraints).
