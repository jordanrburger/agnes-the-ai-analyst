# Brain Score Phase 3: running a chat attempt as a persona — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read `00-overview.md` first; it fixes the names this phase shares.

**Goal:** A chat attempt can run with exactly one persona's data authority (grants, data packages, row policies with the persona's variables), admin powers off, strictly read-only, in a disposable workspace, owned by `brain-score-runner@system.local`, and visibly "initiator viewing as persona" to every check, audit row and quota that today tells a person from someone viewing as them.

**Architecture:** The session row carries the binding (persona, initiator, run, attempt). Both minters issue a persona token with a `brain_score` claim and the admin gate closed. `resolve_token_to_user` checks the claim against the row, revalidates the view-as rule on every request and returns the persona wrapped with the initiator as read actor (`via="brain_score"`). Every consumer of `is_view_as` then refuses what view-as refuses. A request-scoped stamp from a new ASGI middleware enforces read-only on REST, an MCP middleware enforces it per tool, and the audit boundary re-attributes rows. Workspace, caps, quota and the admin live tail follow the binding.

**Tech Stack:** Python 3 / FastAPI (pure ASGI middleware) / Postgres (Alembic) / MCP Python SDK middleware / existing chat manager, broker and Docker sandbox provider.

**Spec:** `docs/superpowers/specs/2026-12-01-brain-score-design.md`, Part 2 §3 (Identity) and Appendix A findings 1–6 and 14. Overview: `docs/superpowers/plans/2026-12-01-brain-score/00-overview.md`. Branch: `mj/brain-score-identity`, worktree `.claude/worktrees/brain-score-identity`.

## Contract issues

Resolved in the overview: `checked_binding` checks the session binding and `revalidate` the initiator and persona; run status is Phase 4's; the in-process tool runtime refuses a scoring session (Task 9); a narrowed default agent is refused at mint (Task 3) and left out of runs by Phase 4; Phase 2 reuses the existing `require_human_credential`.

## Global Constraints

- **Name clash.** `acting_user_id` is also an existing function, `app/auth/session_binding.py:40` `acting_user_id(user)` (55 references). The new column, the `ChatSession` attribute and the `ScoringBinding` field keep the spec's name; never import the function and the attribute under the same name in one module.
- **The persona's agent.** A plain persona token is safe only for an agent whose every mode is `'all'` (`agent_is_passthrough`, `src/agent_scope_intersection.py:480`) and that the persona owns (the default agent is per owner, `app/api/chat.py:461-474`). Any other agent is refused at mint with `401 scoring_agent_not_passthrough`; `agent_id=None` is allowed.
- **Migration number.** Phase 2 adds a `0705` revision in parallel. Take the next free number when you branch (today `0705`; `migrations/HEAD` is `0704_schedule_tool_grants`). Whichever lands second renumbers with `python3 scripts/dev/renumber_migration.py`. There is no FK to `brain_score_runs` or `brain_score_attempts`, because those tables do not exist on this branch.

- `CLAUDE.md` rules apply. The ones this phase touches: 2 (no comments in added lines), 4 (the PG-only column is an Alembic revision; the DuckDB backend refuses), 6, 7 (no new route, but `admin_chat.py` routes change behaviour), 8 (docs in the same PR), 13 (tests only under the security exception, listed per task), 21 (DB reads in ASGI middleware go off the loop).
- System user: `brain-score-runner@system.local`, display name `Brain Score Runner`, `kind = system`, **no** Everyone membership.
- Claim key `"brain_score"`, value `{"run": <run_id>, "attempt": <attempt_id>, "initiator": <initiator_user_id>}`. `sub` is the persona.
- Read-actor marker `via="brain_score"`. Session origin `"brain_score"` (a refused origin).
- Refusal code for read-only: `brain_score_read_only`, HTTP 403, body `{"error": "brain_score_read_only", "detail": "This conversation is a Brain Score attempt and is read-only."}`.
- `ScoringAuthorityLost.reason` values: `initiator_not_admin`, `initiator_inactive`, `viewer_not_permitted`, `persona_inactive`, `persona_missing`, `binding_mismatch`, `session_closed`.
- Runner concurrency ceiling: `max(chat.concurrency_per_user, 4)`. 4 is the top of `brain_score.parallel_attempts`.
- Phase 3 has no product caller. Nothing user-visible ships. The changelog is one `### Internal` fragment.

## Review Focus

1. **A token replayed after its attempt ended.** The session is killed and archived, or the binding columns no longer match the claim. Every request fails with `401` (`session_closed` / `binding_mismatch`). Test in Task 4.
2. **Bearer forwarding.** Foundation tools forward the bearer to internal HTTP (`app/api/mcp_streamable.py:133`), and the broker replays under a fresh mint (`app/api/broker.py:851`). Both still arrive with the claim. The persona is never reduced to a bare `sub` (`_current_passthrough_caller`, `app/api/mcp_streamable.py:332`; `reader_context`, `app/services/passthrough_call.py:161`). Test in Task 4.
3. **A GET or a read-marked tool that mints a credential or link.** Examples: `connection_offer` → `GET /api/v1/chat-connections/card`, `agent_session_file_download` → `POST …/files/link`, `agnes_data_app_credentials`. Each is refused under the claim. Test in Task 5.
4. **The initiator scoring as themselves** (`initiator == persona`). `is_view_as` stays true for `via="brain_score"`, so personal credentials are still refused. Test in Task 4.
5. **Two attempts for different personas at once.** The MCP token cache, the workspace and the Docker mounts never cross between them. Tests in Tasks 3 and 6; live check in Task 11.

---

## File map

| File | Change |
|---|---|
| `migrations/versions/0705_chat_session_scoring_binding.py` | new: four nullable columns + all-or-none CHECK |
| `app/chat/types.py:62-125` (`ChatSession`) | four `Optional[str] = None` fields |
| `src/repositories/chat_sessions_pg.py:146` (`_row_to_session`), `:240` (`create_session`) | read and write the columns |
| `app/chat/persistence.py:180-229` | forward; DuckDB refuses (`RequiresPostgresBackend`) |
| `app/chat/manager.py:3534` (`create_session`), `:5156-5167` (`_native_ticket_scopes`), `:5556`/`:6993`/`:7262` (session-dir dispatch) | `scoring=` parameter; narrowed tickets; scoring workdir |
| `app/auth/scoring_identity.py` | new: binding, claim, revalidate, request stamp, read-only rules, `is_scoring_runner` |
| `app/auth/system_users.py:137-165` | `BRAIN_SCORE_RUNNER_USER_EMAIL`, `ensure_brain_score_runner_user` |
| `src/service_accounts.py:43-50` | runner email in `SYSTEM_IDENTITY_EMAILS` |
| `app/main.py:2369-2374` | seed the runner at startup; `:3759-3765` register the middleware |
| `app/api/broker.py:641-714`, `:1108-1139`, `:1290` | scoring mint; refuse data-apps and git brokers |
| `app/api/sandbox_foundation.py:26-138` | scoring mint, per-attempt cache, `drop_mcp_token` |
| `app/auth/pat_resolver.py:806-899` | scoring branch |
| `src/source_access/principal.py:55-61` | `is_view_as` true for `via="brain_score"` |
| `src/source_access/session_origin.py:13-91` | origin `brain_score` (refused) + hint |
| `app/auth/admin_gate.py:107`, `:224` | explicit exclusion of the claim |
| `app/api/mcp_policy.py:160-196`, `:205-230` | `CallerAuthority.read_via`, `rate_limit_as` |
| `app/services/passthrough_call.py:154-167`, `:220-320` | carry the read actor; refuse personal and mutating passthrough |
| `app/api/mcp_streamable.py:332-356`, `:1073-1104` | keep the read actor; scoring tool middleware |
| `app/api/certified_queries.py:920-941` (`_fetch_inputs_as_caller`) | carried through `caller_authority` |
| `app/middleware/scoring_readonly.py` | new ASGI middleware |
| `app/chat/session_identity.py:43`, `app/chat/workdir.py:877-886` | content principal = persona |
| `app/chat/runtime_workspace.py:45-55`, `app/chat/workdir.py` | per-attempt scoring root, prepare and purge |
| `app/chat/docker_provider.py:486-497`, `:519-600`; `app/chat/computer_provider.py:529` | mounts confined to the scoring root; computer runtime refused |
| `app/chat/config.py:439-461` | `is_scoring_runner` in the three cap functions |
| `app/api/query.py:501-530`, `:2935-2936` (+ every `quota.*(user=…)` key) | `_quota_key(user)` |
| `src/audit_context.py:221-251` | scoring attribution |
| `app/api/admin_chat.py:392-531`, `:554` | refuse runner sessions to admins who may not view as the persona |
| `app/chat/headless.py:262-407` | `run_one_shot(..., scoring=...)` |
| `src/audit_events.py` | `brain_score.request_refused`, `brain_score.authority_lost` |
| `docs/RBAC.md` (after `### View-as`, :1202), `docs/table-access-policies.md` | docs |
| `changelog.d/brain-score-identity.md` | `### Internal` |
| tests | `tests/db_pg/test_brain_score_identity_pg.py` (new), `tests/test_chat_one_shot_hooks.py`, `tests/test_chat_workdir.py`, `tests/test_chat_docker_provider.py`, `tests/test_admin_chat.py`, `tests/test_auth_system_users.py`, `tests/e2e/test_brain_score_workspace_docker.py` (new, gated) |

**Why each test is allowed (rule 13).** Every new test sits under the named *security boundary* exception: it pins one way out of the persona's authority. No test pins wording or incidental structure.

---

### Task 1: Session binding columns

**Files:**
- Create: `migrations/versions/0705_chat_session_scoring_binding.py`, `migrations/shipped/0705_chat_session_scoring_binding`; rewrite `migrations/HEAD`
- Modify: `app/chat/types.py` (`ChatSession`, after `model` at :118), `src/repositories/chat_sessions_pg.py:146-200`, `:240-310`, `app/chat/persistence.py:180-229`

**Interfaces:**
- Produces: `ChatSession.acting_user_id`, `.brain_score_run_id`, `.brain_score_attempt_id`, `.initiator_user_id` (all `str | None`). `ChatSessionsPgRepository.create_session(..., acting_user_id: str | None = None, brain_score_run_id: str | None = None, brain_score_attempt_id: str | None = None, initiator_user_id: str | None = None)`. The persistence wrapper takes the same four keywords.

- [ ] **Step 1: Migration.** Use the `0704` shape: `SET LOCAL lock_timeout = '5s'`, then `op.add_column("chat_sessions", sa.Column(<name>, sa.String(), nullable=True))` for the four names, then `op.create_check_constraint("ck_chat_sessions_scoring_binding_complete", "chat_sessions", "(acting_user_id IS NULL) = (brain_score_run_id IS NULL) AND (acting_user_id IS NULL) = (brain_score_attempt_id IS NULL) AND (acting_user_id IS NULL) = (initiator_user_id IS NULL)")`. `downgrade` drops the constraint and the columns. Add an empty `migrations/shipped/<id>` marker and rewrite `migrations/HEAD` (`scripts/dev/renumber_migration.py` does both).
- [ ] **Step 2: Repository and type.** Read the columns with `row.get(...)`, the same "one revision behind" posture as `memory_off` (:175). Insert them in `create_session`'s INSERT (:283-305). In `app/chat/persistence.py`, if any of the four is set on the DuckDB path, raise `RequiresPostgresBackend("a Brain Score attempt (chat_sessions.acting_user_id)")`. Use the same shape as `memory_off` at :227-229.
- [ ] **Step 3: Run** `.venv/bin/alembic upgrade head` against a scratch PG (`verify-agnes-app` launch does this), then `.venv/bin/pytest tests/db_pg -k "alembic or chat_session" -q -n 4`. Expected: PASS. Also confirm the `tests/test_backend_split_guard.py` schema ratchet passes.
- [ ] **Step 4: Commit** `feat(chat): bind a chat session to a Brain Score attempt`.

### Task 2: Scoring identity module, runner user, revalidate

**Files:**
- Create: `app/auth/scoring_identity.py`
- Modify: `app/auth/system_users.py` (after :165), `src/service_accounts.py:43-50`, `app/main.py:2369-2374`, `src/audit_events.py`
- Test: `tests/db_pg/test_brain_score_identity_pg.py` (new), `tests/test_auth_system_users.py`

**Interfaces (all in `app/auth/scoring_identity.py`):**
- `SCORING_CLAIM = "brain_score"`, `SCORING_VIA = "brain_score"`, `SCORING_ORIGIN = "brain_score"`, `REFUSAL_CODE = "brain_score_read_only"`
- `@dataclass(frozen=True) class ScoringBinding: run_id: str; attempt_id: str; initiator_user_id: str; acting_user_id: str`
- `class ScoringAuthorityLost(Exception)` with `reason: str` (values in Global Constraints)
- `binding_from_claims(claims: dict) -> ScoringBinding | None`. Returns `None` when the claim is absent or any of `run`/`attempt`/`initiator`/`sub` is missing or not a non-empty string.
- `binding_claims(binding: ScoringBinding) -> dict` → `{"brain_score": {"run", "attempt", "initiator"}}`
- `binding_of_session(session) -> ScoringBinding | None`. Built from the four columns. `None` when `acting_user_id` is null.
- `revalidate(binding: ScoringBinding) -> None`. In order: the initiator row exists and is active (`initiator_inactive`); `app.auth.admin_gate.person_is_admin(initiator)` (`:99`, gate-free) (`initiator_not_admin`); `app.auth.view_as.viewer_still_permitted(initiator, persona)` (`:282`) (`viewer_not_permitted`); the persona row exists (`persona_missing`) and is active (`persona_inactive`). Memoize per request with `src.request_memo.memoized(("brain_score_revalidate", attempt_id), ...)`. On a raise, write `log_safe(action="brain_score.authority_lost", user_id=initiator, params={"run", "attempt", "persona", "reason"}, result="denied")`.
- `checked_binding(session, claims_binding: ScoringBinding | None) -> ScoringBinding`. Raises `ScoringAuthorityLost("session_closed")` when the session is `None` or `archived`, and `("binding_mismatch")` when `binding_of_session(session) != claims_binding` (skipped when `claims_binding is None`). Then calls `revalidate`.
- `scoring_persona(binding: ScoringBinding) -> dict`. Returns `with_read_actor(users_repo().get_by_id(persona), actor_user_id=initiator, via=SCORING_VIA)` (`src/source_access/principal.py:36`).
- `is_scoring_runner(email: str | None) -> bool`. Case-insensitive equality with `BRAIN_SCORE_RUNNER_USER_EMAIL`.
- `is_scoring_caller(user: object) -> bool`. `read_actor(user)` is not `None` and `.via == SCORING_VIA`.
- Request stamp: `set_active_binding(binding: ScoringBinding | None) -> Token`, `reset_active_binding(token) -> None`, `active_binding() -> ScoringBinding | None` (one `ContextVar`, default `None`)
- Read-only rules: `SCORING_READ_POSTS: tuple[re.Pattern[str], ...]` = `^/api/query(/[A-Za-z0-9_-]+)?$`, `^/api/certified-queries/[^/]+/run$`, `^/api/semantic-models/validate-query$`, `^/api/(graph|facts)/(search|neighbors|edges|aggregate)$`, `^/api/mcp/http/?$`. `SCORING_REFUSED_GETS: tuple[re.Pattern[str], ...]` = `^/api/v1/chat-connections/card$` plus what the Task 5 sweep adds. `SCORING_REFUSED_READ_TOOLS: frozenset[str]` = `{"agent_job_file_download", "agent_session_file_download", "agnes_data_app_credentials", "connection_offer", "artifact_utm_link"}` plus the sweep. `request_allowed(method: str, path: str) -> bool`. `tool_allowed(name: str, read_only: bool) -> bool` (read-only and not refused, matching on the bare name after the last `__`, like `src/source_access/outside_text.py:29`).
- `app/auth/system_users.py`: `BRAIN_SCORE_RUNNER_USER_EMAIL = "brain-score-runner@system.local"`, `BRAIN_SCORE_RUNNER_USER_NAME = "Brain Score Runner"`, `ensure_brain_score_runner_user() -> dict`. Copy `ensure_agnes_instance_user` (:111-134): create, then `mark_system_identity`, then tolerate a concurrent create. Do not add Everyone membership; `ensure_memory_check_runner_user` (:164) adds it, and that difference is deliberate.

- [ ] **Step 1: Write the failing tests** in `tests/db_pg/test_brain_score_identity_pg.py` (`pytestmark = pytest.mark.pg_only`). The `scoring_world` fixture follows `tests/db_pg/_chat_admin_change_world.py:22-90` over `seeded_app_both` with `state_backend == "pg"`. It sets up initiator `admin1`, persona `analyst1` and second persona `viewer1`, seeds the runner, and creates one bound session via `chat_session_repo().create_session(user_email=RUNNER, surface=Surface.API, origin="brain_score", acting_user_id="analyst1", brain_score_run_id="run1", brain_score_attempt_id="att1", initiator_user_id="admin1")`.

```python
def test_demoted_initiator_or_deactivated_persona_fails_revalidate(scoring_world):
    binding = ScoringBinding("run1", "att1", "admin1", "analyst1")
    revalidate(binding)
    remove_admin_membership("admin1")
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "initiator_not_admin"
    restore_admin_membership("admin1"); users_repo().update("analyst1", active=False)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "persona_inactive"
```

In `tests/test_auth_system_users.py`: `test_brain_score_runner_is_a_system_identity_outside_everyone`. It asserts `kind == "system"`, the email is in `SYSTEM_IDENTITY_EMAILS`, the account is not in the Everyone group, and a second call returns the same id.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/db_pg/test_brain_score_identity_pg.py tests/test_auth_system_users.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the module, the runner seed, `SYSTEM_IDENTITY_EMAILS` += runner, and the `app/main.py` seed block next to :2369-2374 (same try/except shape). Add the two `AuditEvent` catalog entries to `src/audit_events.py`.
- [ ] **Step 4: Run** the same command. Expected: PASS. Then `.venv/bin/pytest tests/test_audit_catalog.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(auth): scoring binding, revalidation and the Brain Score runner`.

### Task 3: Mint for the persona (broker and MCP)

**Files:**
- Modify: `app/api/broker.py:641-714` (`_mint_identity_jwt`), `app/api/sandbox_foundation.py:26`, `:60-138`
- Test: `tests/db_pg/test_brain_score_identity_pg.py`

**Interfaces:**
- Consumes: `binding_of_session`, `checked_binding`, `binding_claims` (Task 2)
- Produces: `app/api/sandbox_foundation.drop_mcp_token(session_id: str) -> None`. Pops the cache entry and calls `oauth_clients_repo().revoke_access_token(token)` (`src/repositories/oauth_clients_pg.py:257`).

- [ ] **Step 1: Write the failing test.**

```python
def test_mint_is_persona_with_claim_and_closed_gate_and_mcp_cache_is_per_attempt(scoring_world):
    payload = verify_token(broker._mint_identity_jwt(scoring_world.session_id, admin_gate_closed=False))
    assert payload["sub"] == "analyst1" and payload["scope"] == "chat"
    assert payload["admin_gate_closed"] is True
    assert payload["brain_score"] == {"run": "run1", "attempt": "att1", "initiator": "admin1"}
    first = sandbox_foundation._mint_mcp_access_token(scoring_world.session_id)
    other = scoring_world.bind_second_session(persona="viewer1", attempt="att2")
    assert verify_token(sandbox_foundation._mint_mcp_access_token(other))["sub"] == "viewer1"
    assert sandbox_foundation._mint_mcp_access_token(scoring_world.session_id) == first
    sandbox_foundation.drop_mcp_token(scoring_world.session_id)
    assert oauth_clients_repo().get_access_token(first) is None
    archive(scoring_world.session_id)
    with pytest.raises(HTTPException) as refused:
        broker._mint_identity_jwt(scoring_world.session_id)
    assert refused.value.status_code == 401 and refused.value.detail == "scoring_authority_lost"
```

Add a second case, `test_mint_refuses_a_non_passthrough_or_foreign_agent`. A session bound with an agent whose `tables_mode != "all"`, or one owned by someone else, gets `401 scoring_agent_not_passthrough` from both minters.

- [ ] **Step 2: Run** it. Expected: FAIL.
- [ ] **Step 3: Implement.** In both minters, before any agent or channel branch: if `binding_of_session(session)` is not `None`, call `checked_binding(session, None)`. Map `ScoringAuthorityLost` to `HTTPException(401, "scoring_authority_lost")`. Check the agent per Global Constraints (*The persona's agent*). Mint `create_access_token(user_id=persona, email=persona_email, extra_claims={"scope": "chat", "chat_session_id": session_id, ADMIN_GATE_CLOSED_CLAIM: True, **binding_claims(binding)})`. In the broker, ignore the `admin_gate_closed` argument for scoring: the admin-read exception at `app/api/broker.py:850-852` is overridden. The MCP minter uses the same claims with `typ="session"` and the existing TTL, saves the token with `subject=persona`, and caches it under kind `f"native-scoring-{attempt_id}"`, so `cached[2] == kind` (`:101`) can never match another attempt.
- [ ] **Step 4: Run** it. Expected: PASS.
- [ ] **Step 5: Commit** `feat(chat): mint Brain Score attempts as the persona with the admin gate closed`.

### Task 4: Resolve as view-as does, and carry the read actor through every conversion

**Files:**
- Modify: `app/auth/pat_resolver.py` (new branch after the user/active check at :806-810, before the channel branch at :812), `src/source_access/principal.py:55-61`, `src/source_access/session_origin.py:13-91`, `app/auth/admin_gate.py:107-130`, `:224-247`, `app/api/mcp_policy.py:160-230`, `app/services/passthrough_call.py:154-167`, `:220-320`, `app/api/mcp_streamable.py:332-356`
- Test: `tests/db_pg/test_brain_score_identity_pg.py`

**Interfaces:**
- Consumes: Task 2 and Task 3 tokens (`scoring_world.chat_headers()` = broker mint; `scoring_world.foundation_headers()` = MCP mint)
- Produces: `CallerAuthority.read_via: Optional[str] = None`, `CallerAuthority.rate_limit_as: Optional[str] = None` (`rate_limit_user_id` returns `rate_limit_as` when set). `session_origin.ORIGINS` gains `"brain_score"`, so it is in `REFUSED_ORIGINS`, with hint `"This conversation is a Brain Score attempt run as another person. Reads under that person's own source identity are not available in it."`

- [ ] **Step 1: Write the failing tests.** Fixture data: register `orders` (granted to a group holding `analyst1` only, with row policy `region_owner = $user_email`) and `salaries` (no grant to the persona). Copy the registration and policy helpers from `tests/test_access_policy_no_leak_sweep.py:135-148`. Give `analyst1` one private session (`private=True`) and one per-user MCP source credential, using the shapes in `tests/db_pg/test_chat_read_only_passthrough_pg.py:39-66`.

```python
def test_persona_cannot_read_a_table_it_lacks(scoring_world):
    r = scoring_world.client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT * FROM salaries"})
    assert r.status_code == 403
    assert "salaries" not in {t["name"] for t in scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers()).json()["tables"]}

def test_row_policy_binds_persona_email_id_and_groups(scoring_world):
    rows = scoring_world.query("SELECT region_owner FROM orders")
    assert {r["region_owner"] for r in rows} == {"analyst@test.com"}
    assert scoring_world.policy_identity() == ("analyst1", "analyst@test.com", ["Everyone", "orders-readers"])

def test_persona_private_sessions_and_personal_credentials_are_refused(scoring_world):
    listed = scoring_world.client.get("/api/chat/sessions", headers=scoring_world.chat_headers()).json()
    assert scoring_world.private_session_id not in {s["id"] for s in listed["sessions"]}
    assert scoring_world.call_passthrough("crm_query").reason in {"sign_in_refused", "view_as_personal_credential"}
    assert scoring_world.client.get("/api/source-credentials/bigquery", headers=scoring_world.chat_headers()).status_code == 403

def test_scoring_as_yourself_still_refuses_personal_credentials(scoring_world):
    token = scoring_world.bind_second_session(persona="admin1", attempt="att3")
    assert scoring_world.call_passthrough("crm_query", session=token).reason in {"sign_in_refused", "view_as_personal_credential"}

def test_demoted_initiator_or_deactivated_persona_makes_the_next_request_fail(scoring_world):
    assert scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers()).status_code == 200
    remove_admin_membership("admin1")
    assert scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers()).status_code == 401

def test_a_token_after_its_session_closed_or_with_a_forged_binding_is_refused(scoring_world):
    forged = create_access_token("analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": scoring_world.session_id, "admin_gate_closed": True, "brain_score": {"run": "run1", "attempt": "other", "initiator": "admin1"}})
    assert scoring_world.client.get("/api/catalog/tables", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    archive(scoring_world.session_id)
    assert scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers()).status_code == 401

def test_admin_powers_are_off_even_for_an_admin_persona(scoring_world):
    token = scoring_world.bind_second_session(persona="admin1", attempt="att4")
    assert scoring_world.client.get("/api/admin/users", headers=token).status_code == 403
```

Adjust paths to the routes current main exposes, and check each with `rg` before relying on it. The assertion is the contract.

- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `pat_resolver`: if `SCORING_CLAIM in payload`, call `_resolve_scoring(payload, user, request) -> tuple[dict | None, str | None]`. Refuse `invalid_token` for a PAT-like `typ`, a missing `chat_session_id` or a malformed claim. Load the session and run `checked_binding(session, binding_from_claims(payload))`; `ScoringAuthorityLost` → `(None, "scoring_authority_lost")`. Check that `user["id"] == binding.acting_user_id`. Return `scoring_persona(binding)` with `credential_surface="stack"` and `admin_gate_closed=True`, after `_stash_payload`. Do **not** apply the persona's `session_revoked_before` (`:885`): the token is not the persona's sign-in. Do not call `_schedule_group_resync` either.
  - `principal.is_view_as`: return `True` when `read_actor(user).via == SCORING_VIA`, even when actor equals subject.
  - `admin_gate.chat_admin_reads_open` and `chat_admin_change_eligibility`: return `False` / `None` when `SCORING_CLAIM in payload`. This is structural already (`own_web_chat`, `:141-169`, requires owner == `sub`), and the explicit check makes it independent of that.
  - `mcp_policy.caller_authority`: for a dict carrying a read actor, set `read_via`. When `read_via == SCORING_VIA`, also set `is_admin=False` and `rate_limit_as=<runner id>`.
  - `passthrough_call.reader_context` (:161): pass the dict itself to `caller_authority`, never `{"id": ...}`.
  - `passthrough_call._gate`: when `authority.read_via == SCORING_VIA`, refuse `tool.mutating is not False` (`mutating_tool`) and a `per_user` source (`view_as_personal_credential`) before `enforce_personal_sign_in` (:289).
  - `mcp_streamable._current_passthrough_caller`: when the resolved principal is a dict with a read actor, return the dict, not `str(sub)`.
  - Certified queries: `_fetch_inputs_as_caller` (`app/api/certified_queries.py:920-941`) goes through `agent_call_authority(user, ...)` → `caller_authority`. Confirm with the test that an input needing the persona's own sign-in is refused.
- [ ] **Step 4: Run** the file. Expected: PASS. Then run `.venv/bin/pytest tests/test_view_as_readonly.py tests/db_pg/test_chat_read_only_passthrough_pg.py tests/db_pg/test_chat_admin_change_middleware_pg.py -q -n 4`. Expected: PASS, so view-as and admin-change behaviour are unchanged.
- [ ] **Step 5: Commit** `feat(auth): resolve Brain Score tokens as the persona viewed by the initiator`.

### Task 5: Read-only, enforced where the operation runs

**Files:**
- Create: `app/middleware/scoring_readonly.py`
- Modify: `app/main.py:3759-3765`, `app/api/mcp_streamable.py:1073-1104`, `app/api/broker.py:1139`, `:1290`, `app/chat/manager.py:5156-5167` and `LiveSession` (:1256), `app/auth/scoring_identity.py` (sweep results)
- Test: `tests/db_pg/test_brain_score_identity_pg.py`

**Interfaces:**
- `ScoringReadOnlyMiddleware(app)`, pure ASGI, modelled on `app/middleware/view_as_readonly.py:119-171` and `app/middleware/admin_gate_closed.py:45-60`. It reads the bearer, `verify_token` (signature only, no DB), and `binding_from_claims`. With no binding it passes through. Otherwise it refuses WebSocket handshakes (close 1008), refuses requests where `request_allowed(method, routed_path)` is false (the 403 body in Global Constraints, `cache-control: no-store`), and otherwise wraps the call in `set_active_binding(binding)` / `reset_active_binding` in `finally`. Refusals write `brain_score.request_refused` through `run_in_threadpool(log_safe, ...)`. Register it next to `AdminGateClosedMiddleware`.
- `_refuse_scoring_writes(ctx, call_next)` appended to `mcp.middleware` in `_register_dynamic_tools`. On `tools/call`, with a scoring token (`get_access_token()` → `binding_from_claims`), it calls `revalidate(binding)` and refuses unless `tool_allowed(name, read_only_hint)`. It looks up annotations from the server's tool manager, as `src/source_access/outside_text.py:112-125` does. The refusal is an MCP error result carrying `REFUSAL_CODE`.
- `LiveSession.scoring: bool = False`, set at spawn from `session.brain_score_attempt_id is not None`. `_native_ticket_scopes` returns `{"main": "main", "mcp": "mcp", "foundation_mcp": "foundation_mcp"}` for it: no `data_apps`, no `git`.

- [ ] **Step 1: Sweep.** List `@tool(read_only=True)` functions in `app/api/mcp/foundation_tools.py` whose bodies call `_signed_link_result`, mint a ticket or token, hit `/card`, `/credentials`, `/link` or `/preview`, or start an upstream sign-in. Add each name to `SCORING_REFUSED_READ_TOOLS`, and each GET route they call that mints something to `SCORING_REFUSED_GETS`. Do the same for the stdio server's read-only allowlist (`app/chat/runner.py:253`, `_READ_ONLY_AGNES_MCP_TOOLS`): those calls reach REST through the broker and are caught there. Record the list in the PR description.
- [ ] **Step 2: Write the failing tests.**

```python
def test_rest_write_is_refused_under_the_claim(scoring_world):
    r = scoring_world.client.post("/api/memory/notes", headers=scoring_world.chat_headers(), json={"text": "x"})
    assert r.status_code == 403 and r.json()["error"] == "brain_score_read_only"
    assert scoring_world.client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT 1"}).status_code == 200

def test_write_mcp_tool_is_refused_under_the_claim(scoring_world):
    result = scoring_world.call_foundation_tool("memory_note_create", {"text": "x"})
    assert result.isError and "brain_score_read_only" in result.content[0].text

def test_download_link_tool_is_refused_under_the_claim(scoring_world):
    result = scoring_world.call_foundation_tool("agent_session_file_download", {"session_id": scoring_world.session_id, "path": "outputs/a.csv"})
    assert result.isError and "brain_score_read_only" in result.content[0].text
    assert scoring_world.client.get("/api/v1/chat-connections/card", headers=scoring_world.chat_headers(), params={"service": "Gmail"}).status_code == 403

def test_data_app_ticket_and_direct_broker_paths_are_refused(scoring_world, manager):
    assert set(manager._native_ticket_scopes(scoring_world.live())) == {"main", "mcp", "foundation_mcp"}
    r = scoring_world.client.post("/api/broker/data-apps", headers=scoring_world.ticket_headers("data_apps"), json={"method": "GET", "path": "/api/data-apps"})
    assert r.status_code == 403 and r.json()["detail"] == "brain_score_read_only"
    r = scoring_world.client.get("/api/broker/data-apps.git/app1/info/refs", headers=scoring_world.ticket_headers("data_apps"))
    assert r.status_code == 403 and r.json()["detail"] == "brain_score_read_only"
    r = scoring_world.client.post("/api/broker/agnes-api", headers=scoring_world.ticket_headers("main"), json={"method": "POST", "path": "/api/memory/notes", "body": {"text": "x"}})
    assert r.status_code == 403
```

Tool and route names are examples. Use any write tool and any write route current main has, and check them with `rg` first. The broker prefix is `/api/broker` (`app/api/broker.py:113`); the git proxy is `/data-apps.git/{slug}/{path}` (`:1276-1287`).

- [ ] **Step 3: Run** them. Expected: FAIL.
- [ ] **Step 4: Implement** the middleware, the MCP middleware, the ticket scopes, and in `data_apps_broker` (:1290) and `data_apps_git_broker` (:1139) a 403 `brain_score_read_only` when the ticket's session has a binding. These sit next to the existing `outside_text` checks and are defense in depth for a ticket minted before this change. The provider proxy (`/anthropic`, :1864) stays open for the model call. Add the same `refused_provider_request` check outside-text sessions get (:1975-1993), so a request that declares `mcp_servers` or a non-`custom` tool is refused.
- [ ] **Step 5: Run** the file plus `.venv/bin/pytest tests/test_view_as_readonly.py tests/test_outside_text_approvals.py -q`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(auth): Brain Score attempts are read-only at every receiving operation`.

### Task 6: Content principal and a fresh workspace per attempt

**Files:**
- Modify: `app/chat/session_identity.py:43`, `app/chat/workdir.py:877-886` and new methods near `prepare_channel_session_dir` (:1348), `app/chat/runtime_workspace.py:45-55`, `app/chat/manager.py:5556`, `:6993`, `:7262` (the action/channel/user dispatch), `app/chat/docker_provider.py:486-497`, `app/chat/computer_provider.py:529`
- Test: `tests/test_chat_workdir.py`, `tests/test_chat_docker_provider.py`

**Interfaces:**
- `app/chat/workdir.scoring_root(chat_id: str) -> Path` = `get_data_dir() / "scoring" / chat_id`. It is contained the way `_contained_session_dir` (:339) does it.
- `WorkdirManager.prepare_scoring_session_dir(self, session: ChatSession) -> Path`. It removes any existing root, then builds `root/workspace` from the persona: the workspace tree as in `run_init` (:698-765) but for `persona_email` into `root/workspace`, **without** the roster stamp and `upsert_workdir` (:759-765). Those are keyed by the persona's email and would mark the persona's own workspace initialized, so split them out of `run_init` into the existing caller. Then it runs `_reconcile_feature_gated_skills`, `_reconcile_marketplace(ws, persona_email)` and the corporate-memory materialize without `record_user_delivery`. It creates an empty `snapshots` and `uploads`, and returns `root/sessions/<chat_id>`, laid out like `prepare_session_dir` (:767-875) with links into `root/workspace` only.
- `WorkdirManager.purge_scoring_session_dir(self, chat_id: str) -> None` removes `scoring_root(chat_id)` (unlink if symlink, `rmtree` otherwise).
- `runtime_workspace.workspace_dir`: a session with a binding → `scoring_root(id) / "sessions" / id`.
- `content_principal(session, owner)`: with a binding, it ignores `owner` and returns `scoring_persona(checked_binding(session, None))`. `ScoringAuthorityLost` → `None` (deliver nothing). `_session_marketplace_identity` does the binding check before its `:883` shortcut.
- `ChatManager`: one `_prepare_scoring_session_dir(session) -> Path` used at the three dispatch sites, before the action and channel branches. `ComputerSandboxProvider.spawn` raises `SessionRuntimeUnavailable("brain_score_runtime_unsupported")` for a bound session.
- Docker: `_workspace_dir` (:486) already resolves `workdir.parent.parent / "workspace"` when the parent is `sessions`, which is `root/workspace`. Confirm by test; no code change is expected.

- [ ] **Step 1: Write the failing tests.**

```python
def test_scoring_workspaces_are_per_attempt_and_purged(workdir_mgr, bound_session):
    a = workdir_mgr.prepare_scoring_session_dir(bound_session("att1", persona="analyst@test.com"))
    b = workdir_mgr.prepare_scoring_session_dir(bound_session("att2", persona="viewer@test.com"))
    (a / "snapshots" / "leak.parquet").write_bytes(b"x")
    assert not (b / "snapshots" / "leak.parquet").exists()
    assert (a / "snapshots").resolve().is_relative_to(scoring_root(a.name))
    assert not workdir_mgr.user_workspace("analyst@test.com").exists()
    workdir_mgr.purge_scoring_session_dir(a.name)
    assert not scoring_root(a.name).exists()

def test_docker_mounts_of_a_scoring_session_stay_inside_its_root(provider, workdir_mgr, bound_session):
    sdir = workdir_mgr.prepare_scoring_session_dir(bound_session("att1", persona="analyst@test.com"))
    sources = {m["source"] for m in provider._mounts(sdir)}
    assert all(Path(s).resolve().is_relative_to(scoring_root("att1-chat")) for s in sources)
```

In `tests/db_pg/test_brain_score_identity_pg.py`: `test_content_principal_is_the_persona_and_fails_closed`. It asserts `content_principal(session, runner_row)["id"] == "analyst1"`, that `is_view_as` is true for the result, and that it returns `None` after the initiator is demoted.

- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** them, plus `.venv/bin/pytest tests/test_chat_workdir.py tests/test_chat_docker_provider.py -q -n 4`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(chat): Brain Score attempts get the persona's content in a disposable workspace`.

### Task 7: Caps, query quota, audit attribution

**Files:**
- Modify: `app/chat/config.py:439-461`, `app/api/query.py:501-530`, `:2935-2936` and every other `quota.*(user=…)` key whose value derives from `_identity_for_audit` (`:5423`, `:6105`, `:6147-6158`, `:6558`, `:6590`, `:6721`, `:7003-7004`), `src/audit_context.py:221-251`
- Test: `tests/test_chat_config.py`, `tests/db_pg/test_brain_score_identity_pg.py`

**Interfaces:**
- `concurrency_cap_for` → `max(cap, 4)` for `is_scoring_runner(email)`. `daily_spend_cap_for` → `0.0`. `daily_topup_usd` → `0.0`. The check-runner branches are unchanged. `reaches_everyone_from_row` (`app/auth/access.py:213-220`) is **not** extended.
- `app/api/query._quota_key(user) -> str` returns `BRAIN_SCORE_RUNNER_USER_EMAIL` when `is_scoring_caller(user)`, else the current `email or id or "anon"`. Authorization and row binding still use `user`.
- `apply_view_as_attribution(user_id, params)`: after the ticket branch, when `active_binding()` is set and `user_id in (None, binding.acting_user_id)`, return `(binding.initiator_user_id, {**params, "viewed_as": persona, "brain_score_run": run_id, "brain_score_attempt": attempt_id})` (setdefault). Both repositories call it (`src/repositories/audit_pg.py:132`, `src/repositories/audit.py:148`).

- [ ] **Step 1: Write the failing tests.**

```python
def test_query_audit_row_names_initiator_persona_run_and_quota_charges_runner(scoring_world):
    scoring_world.client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT 1"})
    row = latest_audit("query.execute")
    assert row["user_id"] == "admin1"
    assert row["params"]["viewed_as"] == "analyst1" and row["params"]["brain_score_run"] == "run1"
    assert quota_tracker().daily_count("brain-score-runner@system.local") == 1
    assert quota_tracker().daily_count("analyst@test.com") == 0
```

In `tests/test_chat_config.py`: `test_scoring_runner_caps`. It asserts the runner's cap is `>= 4`, its spend cap is `0.0` and its top-up is `0.0`, and that a person's values are unchanged.

Use the action name `query.py` actually writes (`_action`, :3250) and the tracker's real read method.

- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** them. Expected: PASS.
- [ ] **Step 5: Commit** `feat(auth): Brain Score reads are audited as the initiator and charged to the runner`.

### Task 8: Live chat tail refuses runner sessions

**Files:**
- Modify: `app/api/admin_chat.py:392-428` (`tail_ticket`), `:431-531` (`admin_tail`, and the log path at :500 through `runtime_workspace.workspace_dir`), `:554`
- Test: `tests/test_admin_chat.py`, or the PG file if the binding needs PG

**Interfaces:**
- `_scoring_withheld(session, viewer_user_id: str) -> bool`. True when `binding_of_session(session)` is set and not (`person_is_admin(viewer)` and `viewer_still_permitted(viewer, persona)` and the persona is active). `tail_ticket` → 403 `transcript_withheld`. `admin_tail` → close 4403 `transcript_withheld`, re-checked per batch next to `_repository_touched_now` (:517).

- [ ] **Step 1: Write the failing test.**

```python
def test_chat_tail_hides_runner_session_from_admin_who_may_not_view_as_persona(scoring_world, monkeypatch):
    monkeypatch.setattr("app.auth.view_as.viewer_still_permitted", lambda viewer, target, conn=None: viewer != "admin2")
    assert scoring_world.client.post(f"/admin/chat/{scoring_world.session_id}/tail-ticket", headers=scoring_world.browser_headers("admin2")).status_code == 403
    assert scoring_world.client.post(f"/admin/chat/{scoring_world.session_id}/tail-ticket", headers=scoring_world.browser_headers("admin1")).status_code == 200
```

Prefer real super-admin mode with a protected persona over the monkeypatch if the fixture supports it (`app/auth/super_admin.py:86`, `:219`).

- [ ] **Step 2: Run** it. Expected: FAIL. **Step 3: Implement.** **Step 4: Run** it plus `tests/test_admin_chat.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(chat): the admin live tail follows the view-as rule for Brain Score sessions`.

### Task 9: `run_one_shot(..., scoring=...)`

**Files:**
- Modify: `app/chat/headless.py:262-407`, `app/chat/manager.py:3534-3700` (`create_session(..., scoring: ScoringBinding | None = None)` → the four columns; `assert_email_may_use` (:3569) gets the persona's email for a scoring session, so the persona's own default agent passes on a runner-owned session), `app/chat/tool_runtime.py` (refuse a scoring session)
- Test: `tests/test_chat_one_shot_hooks.py` (extend `_RecordingManager`, :11-50)

**Interfaces:**
- `run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, ..., scoring: ScoringBinding | None = None) -> dict`. With `scoring` set:
  - require `user_email == BRAIN_SCORE_RUNNER_USER_EMAIL`, else `ValueError("scoring_requires_runner")`;
  - skip the in-process branch (:314-330) whatever the agent's stored runtime, so scoring always takes the sandbox path that this phase secures;
  - `revalidate(scoring)` before `create_session` and again before `send_user_message`;
  - `create_session(..., origin="brain_score", memory_off=True, scoring=scoring)`;
  - in `finally`: `manager.kill(chat_id, reason="brain_score_attempt_done", revoke_preview_tokens=True)`, `drop_mcp_token(chat_id)`, `manager._workdir_mgr.purge_scoring_session_dir(chat_id)`, each guarded and logged like `_kill_abandoned` (:410). The session row is not archived here, because Phase 4 reads its messages and then archives it.
- Return shape unchanged.
- `app/chat/tool_runtime.py`: its `run_one_shot` and its turn entry raise `ValueError("scoring_requires_sandbox")` when handed a session with a binding (`binding_of_session(session)` is not `None`), before any tool runs. The in-process runtime never carries the binding, so it never answers as a persona.

- [ ] **Step 1: Write the failing tests.**

```python
def test_scoring_binds_the_session_and_cleans_up(fake_manager, monkeypatch):
    calls = []
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", lambda b: calls.append(("revalidate", b.attempt_id)))
    _run(fake_manager, user_email=RUNNER, scoring=BINDING)
    created = fake_manager.created[0]
    assert created["scoring"] == BINDING and created["memory_off"] is True and created["origin"] == "brain_score"
    assert calls == [("revalidate", "att1"), ("revalidate", "att1")]
    assert fake_manager.killed and fake_manager.purged == [created["id"]]

def test_scoring_stops_before_create_when_authority_is_lost(fake_manager, monkeypatch):
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", raise_lost("initiator_not_admin"))
    with pytest.raises(ScoringAuthorityLost):
        _run(fake_manager, user_email=RUNNER, scoring=BINDING)
    assert fake_manager.created == []

def test_scoring_requires_the_runner(fake_manager):
    with pytest.raises(ValueError, match="scoring_requires_runner"):
        _run(fake_manager, user_email="analyst@test.com", scoring=BINDING)

def test_scoring_never_takes_the_in_process_runtime(fake_manager, tools_runtime_agent):
    _run(fake_manager, user_email=RUNNER, agent_id=tools_runtime_agent, scoring=BINDING)
    assert fake_manager.created and fake_manager.in_process_calls == []
    with pytest.raises(ValueError, match="scoring_requires_sandbox"):
        tool_runtime.run_one_shot(fake_manager, session=fake_manager.created_session(0), prompt="x")
```

Adjust the `tool_runtime.run_one_shot` call to its real signature; the assertion is the contract.

- [ ] **Step 2: Run** them. Expected: FAIL. **Step 3: Implement.** **Step 4: Run** `tests/test_chat_one_shot_hooks.py`. Expected: PASS (existing cases unchanged).
- [ ] **Step 5: Commit** `feat(chat): run_one_shot can run an attempt as a Brain Score persona`.

### Task 10: Docs and changelog

**Files:**
- Modify: `docs/RBAC.md` (new `### Running as a persona (Brain Score)` after `### View-as`, :1202), `docs/table-access-policies.md` (one line: a Brain Score attempt binds `$user_email`, `$user_id`, `$user_groups` to the persona)
- Create: `changelog.d/brain-score-identity.md`

- [ ] **Step 1:** The RBAC section is at most 25 lines. It covers: who the session belongs to (runner); whose authority it uses (the persona, admin off); the token claim; revalidation on every request; the read-only set (read POSTs, refused tools and GETs); the workspace; audit and quota attribution; the live tail rule. Name the files in code spans.
- [ ] **Step 2:** Changelog fragment:

```markdown
### Internal
- Chat sessions can be bound to a Brain Score attempt that runs as another person: their data access,
  admin powers off, read-only, a fresh workspace per attempt, audited as the admin who started it.
  Nothing uses it yet.
```

- [ ] **Step 3:** `.venv/bin/pytest tests/test_changelog_integrity.py -q`. Expected: PASS. No C4 change: no new process, datastore or relationship; the middleware is inside the `api` container. Say so in the PR body.
- [ ] **Step 4: Commit** `docs: running a chat attempt as a persona`.

### Task 11: Live check on a real sandbox runtime

This phase has no product caller, and `verify-agnes-app` runs without Docker and without an LLM key (`.claude/skills/verify-agnes-app/SKILL.md:140`, `:242`). The workspace boundary therefore needs a real Docker sandbox.

**Files:**
- Create: `tests/e2e/test_brain_score_workspace_docker.py`, gated like `tests/e2e/test_docker_sandbox_smoke.py:26-30` (`AGNES_E2E_DOCKER=1`, `APPS_RUNNER_TOKEN`)

- [ ] **Step 1: Write the test** `test_restricted_attempt_after_and_alongside_a_privileged_one_sees_none_of_its_files`. It spawns two bound sessions (persona with `orders`, persona without) through `ChatManager` against the Docker provider, both alongside and one after the other. It `docker exec`s a file into attempt A's `snapshots/` and `/work`, then asserts that attempt B's container lists neither. It asserts that `docker inspect` mounts for B name only paths under B's scoring root. After `run_one_shot` cleanup, A's root and container are gone. No LLM turn is needed: the prompt is never answered, and the test reads mounts and files only.
- [ ] **Step 2: Run** it on a Docker-capable host. This laptop: `AGNES_E2E_DOCKER=1 .venv/bin/pytest tests/e2e/test_brain_score_workspace_docker.py -q`. If Docker is not running here, use `offload -- env AGNES_E2E_DOCKER=1 .venv/bin/pytest tests/e2e/test_brain_score_workspace_docker.py -q` on home-mac. Expected: PASS. Paste the output into the PR.
- [ ] **Step 3: Run the boundary end to end** on `verify-agnes-app` (PG, no Docker). Launch, create `analyst@verify.localhost` with one granted table and one row policy on `$user_email`, bind a session with a short Python snippet in the worktree venv (Tasks 1–3 functions), and drive the REST API with the minted token. Check: query of the granted table returns only the persona's rows; the ungranted table is 403; `POST` to a write route is `brain_score_read_only`; the audit page shows the row under the admin with `viewed_as`. Save the curl transcript as PR evidence. Tear down per the skill's Cleanup.
- [ ] **Step 4: Commit** `test(e2e): Brain Score workspaces do not cross between attempts`.

### Task 12: Review, gates, PR

- [ ] **Step 1:** `python3 scripts/verify_syncmap.py`. Expected: no BLOCKING. Fix any WARN (comments, env vars).
- [ ] **Step 2:** `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`. Expected: PASS. Then `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`. Expected: PASS.
- [ ] **Step 3:** `/agnes-review --adversarial` on the branch diff. It must include `agnes-reviewer-rbac` (touches `app/auth/`, `app/api/`), `agnes-reviewer-parity` (migration, `chat_sessions_pg.py`) and `agnes-reviewer-rules`. Fix every blocker and major in the same branch, then re-run until clean. Ask the adversarial reviewer to prove two facts by running real code: a scoring token cannot reach any non-GET route outside `SCORING_READ_POSTS`, and no path converts the persona dict to a bare id before a credential is chosen.
- [ ] **Step 4:** Push `mj/brain-score-identity` and open the PR, ready (not draft), titled `Brain Score phase 3: run a chat attempt as a persona`. The body covers:
  - what the boundary is;
  - the sweep list from Task 5;
  - each test and why it falls under the security exception;
  - the live-check evidence from Task 11;
  - that there is no C4 change;
  - the ticket: "Ticket: TBD by the coordinator".
- [ ] **Step 5:** `gh pr merge <N> --merge --auto`, then `python3 scripts/dev/pr_next_step.py <N>` (`--watch` in the background on WAIT). After the merge, watch `release.yml` until `smoke-test` is green.

---

## Self-review notes

- **Spec §3 coverage.** Build steps map to tasks: 1 → Task 1; 2 → Task 3; 3 → Task 4; 4 → Tasks 2, 4 and 9; 5 → Task 5; 6 → Task 6; 7 → Tasks 6 and 11; 8 → Task 7; 9 → Task 7; 10 needs no code (a real account on the same path, row policies apply because `is_admin_bypass`, `src/access_policy.py:549`, needs admin reach). The "Verify before relying on it" items: tool_runtime (`app/chat/tool_runtime.py:72-73`) is skipped by Task 9 and refuses a bound session; foundation tools resolve through `resolve_token_to_user` (Task 4 test); `create_session` needs no chat grant for the runner (it checks none; `assert_email_may_use` uses the persona, Task 9).
- **Appendix A.** 1 → Tasks 2, 4 and 9 (revalidate at dispatch and on every request; the human credential at start is Phase 2/4); 2 → Task 4; 3 → Tasks 3 and 5; 4 → Tasks 6 and 11; 5 → no new code, docs in Task 10; 6 → Task 8 here (live tail), the rest in Phases 2, 4 and 5; 14 → Task 7.
- **Re-verified citations** against `c7c9d1961d`, wherever they differ from the spec:
  - `with_read_actor` is defined at `src/source_access/principal.py:36`; the spec's `app/auth/dependencies.py:524` is the view-as call site, now `:526`.
  - The admin-gate exceptions are `chat_admin_reads_open:107` and `chat_admin_change_eligibility:224` (the spec says `:155`).
  - `is_check_runner` cap functions are at `app/chat/config.py:439-461`.
  - The runner precedent is `app/auth/system_users.py:144-165`.
  - The MCP token cache key is at `app/api/sandbox_foundation.py:99`, its write at `:137`.
