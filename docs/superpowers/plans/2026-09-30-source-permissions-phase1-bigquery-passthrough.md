# Source-native permissions — Phase 1: BigQuery passthrough — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** implemented in PR #3150, which is still open when this plan lands; `docs/source-permissions.md` arrives with that PR and is not on `main` until it merges. The plan is kept as written; where it differs from the code in PR #3150 (migration ids, the read-only token path, the mode switch amended by the 2026-10-02 plan), that code and, once merged, `docs/source-permissions.md` are authoritative.

**Goal:** When the BigQuery connection is switched to `passthrough`, every BigQuery row a person receives through Agnes is read with that person's own Google credential, so BigQuery's own IAM, row access policies, policy tags and masking decide what they get — and nothing falls back to the service identity.

**Architecture:** A new package `src/source_access/` is the gateway for BigQuery reads in passthrough mode: it resolves the human behind the request, fetches (and refreshes) their delegated Google credential from a new Postgres-only store, builds a per-request `BqAccess` whose client carries that credential and whose DuckDB path is disabled, and turns every failure into a structured refusal. The existing read paths (`run_catalog_query`, `run_remote_select_to_arrow`, v2 sample/scan/estimate, per-table MCP, hybrid query, admin previews) branch into it; the shared analytics connection stops attaching BigQuery in passthrough mode so any path we missed fails closed.

**Tech Stack:** Python 3.12/3.13, FastAPI, SQLAlchemy + Alembic (Postgres), `google-cloud-bigquery` + `google-auth` (`google.oauth2.credentials.Credentials`), Fernet vault (`app/secrets_vault.py`), itsdangerous, Hypothesis, pytest; TLA+ tools 1.7.4; Lean 4.34.1.

**Spec:** `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md` (decisions: `docs/superpowers/maps/source-permissions/`). This plan implements spec §2 (BigQuery row), §3.1 (gateway for BigQuery), §3.2 (identity from the source token, stored on the credential), §3.3, §3.4, §4 (no local copies for BigQuery), §6, §7 step 1 and the BigQuery part of §8. Later plans: Phase 2 catalog/manifest/detection flags, Phase 3 mirror engine + knowledge/provenance, Phase 4 service accounts, data apps, scheduled agents, other sources.

## Global Constraints

- Postgres-only for all new app-state (A3): new repos are `src/repositories/<name>_pg.py` only, registered PG-only; schema via Alembic revision `0179_…`/`0180_…`; append ids to `migrations/shipped_revision_ids.txt`; composite PKs added to `_PK_COLUMNS` in `scripts/migrate_duckdb_to_pg/__init__.py`. On the DuckDB app-state backend the feature fails clean with the typed 501 (`RequiresPostgresBackend`).
- Mode values exactly: `service` | `passthrough` (`mirror` is Phase 3). Key: `data_source.bigquery.enforcement_mode`; resolution order = the default `source_connections` row `config["enforcement_mode"]`, then `instance.yaml` `data_source.bigquery.enforcement_mode`, then `"service"` (existing instances keep today's behaviour). Read on every call, never cached at import.
- Google OAuth scope for data: `https://www.googleapis.com/auth/cloud-platform.read-only` plus `openid email`; `access_type=offline`, `prompt=consent`. Do **not** use `bigquery.readonly` (not accepted by BigQuery v2 methods — map ticket 10). Reuse the existing Google login client (`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`); no new env var for secrets.
  - Later change: this plan first also set `include_granted_scopes=true`; it was dropped from both Google flows after a report that Google merges grants to other clients in the same Cloud project and can fail the authorize step with a Google 500.
- Never put a user credential on: the analytics connection (`get_analytics_db*`), the DuckLake reader, the BigQuery DuckDB session pool, or the process-wide token cache (`connectors/bigquery/auth.py`). Per-request `BqAccess` only; never through `get_bq_access()`'s `lru_cache`.
- No silent fallback: in passthrough mode, any missing/expired credential, unresolvable principal, unsupported path, or BigQuery permission error is a refusal. Never retry under the service identity; never take the ATTACH-catalog fallback.
- Refusal shape (HTTP 403 unless noted): `{"reason": <code>, "connection": "bigquery", "hint": <next step>, ...extra}`. Codes: `credential_missing`, `credential_expired`, `principal_unresolvable`, `identity_mismatch` (callback only), `cross_source_passthrough_unsupported` (400), `local_copy_forbidden`, `passthrough_path_unsupported`, `protected_in_source` (+ `object`, optional `columns`), `source_unavailable` (502).
- Audit: every new action registered in `src/audit_events.py` `CATALOG`; writes through `log_safe`; every new route declared in `src/audit_posture.py` (`POSTURE` / `READ_POSTURE`).
- Every new route: smoke coverage (`tests/db_pg/test_endpoints_smoke.py`) or `KNOWN_UNTESTED` with reason; triple-surface (`tests/test_documentation_api_triple_surface.py`): CLI + MCP, or `_EXEMPT` for browser OAuth routes with the existing reason constant.
- Customer-specific content never in shipped files (no customer names, project ids, hostnames).
- Changelog: one fragment `changelog.d/source-permissions-bigquery-passthrough.md`.
- Local verification per `CLAUDE.local.md`: `scripts/verify_syncmap.py`, the specific test files, `--lane impacted`; the full suite runs in CI on the draft PR.

## Review Focus

1. **A user who never connected Google asks a question in chat that touches a protected BigQuery table** → a `credential_missing` refusal with a connect link reaches the agent and the user; no rows, no service-identity read. (Task 8 test `test_passthrough_without_credential_refuses`.)
2. **Two different users query the same BigQuery table concurrently** → each gets only their own rows; nothing is shared through a connection, pool, client cache or the v2 sample cache. (Task 7 `test_user_bq_access_is_per_credential`, Task 9 `test_sample_cache_bypassed_in_passthrough`, Task 12 e2e concurrency control.)
3. **A statement joins a BigQuery table with a local table** (today: silently read BQ via the service ATTACH) → 400 `cross_source_passthrough_unsupported` with a hint to snapshot-free alternatives; never the ATTACH path. (Task 8 `test_cross_source_join_refused_in_passthrough`.)
4. **The Google refresh token was revoked or killed by session control** → `credential_expired` with reconnect hint, stored credential marked unusable, audit `source_access.token_refresh_failed`; the next request does not hammer Google (cooldown). (Task 5 `test_invalid_grant_marks_expired_and_refuses`.)
5. **BigQuery answers "Access Denied" for a policy-tagged column on `SELECT *`** → `protected_in_source` naming the table and the columns so the agent can retry with `EXCEPT(...)`. (Task 7 `test_policy_tag_denial_maps_to_protected_in_source`.)

---

## File Structure

| File | Responsibility |
|---|---|
| `src/source_access/__init__.py` | Package docstring: the gateway contract; public re-exports |
| `src/source_access/authorize.py` | Pure authorization core mirroring the Lean spec (levels, `authorize`, `meet_all`, `visible`) |
| `src/source_access/refusals.py` | `SourceAccessRefusal` exception + reason codes + `to_detail()` |
| `src/source_access/modes.py` | `bigquery_enforcement_mode()`; `is_bigquery_passthrough()` |
| `src/source_access/principal.py` | `resolve_passthrough_human(user) -> PassthroughHuman` |
| `src/source_access/credentials.py` | `get_valid_access_token(user_id, connection_key)`: read, refresh under lease, invalid-grant handling |
| `src/source_access/google_oauth.py` | Google consent URL, code exchange, id_token claims, refresh — thin wrapper over `connectors/mcp/oauth_client.py` primitives |
| `src/source_access/bigquery.py` | `user_bq_access(user)`; BigQuery error → refusal mapping |
| `src/models/source_access.py` | SQLAlchemy models `SourceUserCredential`, `SourceOAuthFlow` |
| `src/repositories/source_user_credentials_pg.py` | encrypted credential CRUD |
| `src/repositories/source_oauth_flows_pg.py` | single-use connect flows (nonce, PKCE verifier) |
| `migrations/versions/0184_source_user_credentials.py` | both tables |
| `app/auth/source_connect_state.py` | signed state (salt `source-connect-state`) |
| `app/api/source_credentials.py` | connect start / callback / status / disconnect routes |
| `app/main.py` | register router + `SourceAccessRefusal` handler |
| `app/api/query.py` | passthrough branch in `run_catalog_query` and `run_remote_select_to_arrow` |
| `app/api/v2_sample.py`, `app/api/v2_scan.py` | passthrough branches |
| `app/api/mcp_per_table.py`, `app/api/query_hybrid.py`, `app/api/admin.py` (policy previews), `app/api/access.py` (`_count_through_relation`), `app/api/attachments.py` | explicit refusal for BigQuery remote rows in passthrough |
| `src/db.py` (`_reattach_remote_extensions`), `src/ducklake_session.py` (`_refresh_bq_secrets` / `_attach_remote_read_sources`) | backstop: no BigQuery secret/ATTACH on read connections in passthrough |
| `app/switches.py`, `app/api/admin.py` `_KNOWN_FIELDS`, `config/instance.yaml.example`, `docs/feature-flags.md` | the mode setting + switch-on gate |
| `cli/commands/sources.py` (new), `cli/error_render.py` | `agnes sources status|connect|disconnect`; refusal hints |
| `app/api/mcp/foundation_tools.py` | MCP `source_credentials_status` tool |
| web `/me/connections` template (find with `git grep -n "me/connections" app/web`) | BigQuery connect row |
| `tests/source_access/…` | unit tests per module |
| `tests/e2e/source_permissions/test_bigquery_passthrough_e2e.py` | sandbox e2e (gated) |
| `formal/source_permissions/SourceAccess.tla` | header maps actions to the implemented `file:function` |
| `docs/source-permissions.md`, `docs/DEPLOYMENT.md`, `docs/DATA_SOURCES.md`, `docs/api-reference.md`, `app/user_docs/connect-your-tools.md` | admin + user docs |
| `changelog.d/source-permissions-bigquery-passthrough.md` | changelog fragment |

---

### Task 1: Authorization core (Python mirror of the Lean spec) with property tests

**Files:**
- Create: `src/source_access/__init__.py`, `src/source_access/authorize.py`
- Test: `tests/source_access/test_authorize_properties.py`

**Interfaces:**
- Produces:
  - `class Level(IntEnum): HIDDEN = 0; MASKED = 1; CLEAR = 2`
  - `def known(v: Level | None) -> Level` — `None` → `HIDDEN`
  - `def authorize(source: Level | None, agnes_grant: bool, agnes_policy: Level) -> Level`
  - `def meet_all(levels: Iterable[Level]) -> Level` — empty → `HIDDEN`
  - `def run_as(may_use: bool, service_verdict: Level) -> Level`
  - `@dataclass(frozen=True) class Leaf: cell: Hashable; need: Level` and `Combine(a, b)`; `def visible(art, level_of: Callable[[Hashable], Level]) -> bool`

- [ ] **Step 1: Write the failing property tests** (one per Lean theorem; Hypothesis is already a dev dependency — confirm with `grep -n hypothesis pyproject.toml`)

```python
# tests/source_access/test_authorize_properties.py
from hypothesis import given, strategies as st
from src.source_access.authorize import (Level, Leaf, Combine, authorize, known, meet_all, run_as, visible)

levels = st.sampled_from(list(Level))
opt_levels = st.one_of(st.none(), levels)

@given(opt_levels, st.booleans(), levels)
def test_p1_never_wider_than_source(src, grant, pol):
    if src is not None:
        assert authorize(src, grant, pol) <= src

@given(st.booleans(), levels)
def test_p2_unknown_is_hidden(grant, pol):
    assert authorize(None, grant, pol) == Level.HIDDEN

@given(opt_levels, levels)
def test_p2_no_grant_is_hidden(src, pol):
    assert authorize(src, False, pol) == Level.HIDDEN

@given(opt_levels, opt_levels, st.booleans(), st.booleans(), levels, levels)
def test_p3_revocation_monotone(s2, s1, g2, g1, p2, p1):
    # world2 is pointwise at most world1
    if known(s2) <= known(s1) and (not g2 or g1) and p2 <= p1:
        assert authorize(s2, g2, p2) <= authorize(s1, g1, p1)

@given(st.lists(levels, min_size=1))
def test_p6_composite_never_wider(ls):
    for l in ls:
        assert meet_all(ls) <= l

def test_p6_empty_group_is_hidden():
    assert meet_all([]) == Level.HIDDEN

@given(levels)
def test_p8_run_as_requires_grant(v):
    assert run_as(False, v) == Level.HIDDEN
    assert run_as(True, v) == v

def test_p7_visible_sound_and_masked_blocked():
    lv = {"a": Level.CLEAR, "b": Level.MASKED}.__getitem__
    assert visible(Combine(Leaf("a", Level.CLEAR), Leaf("b", Level.MASKED)), lv)
    assert not visible(Leaf("b", Level.CLEAR), lv)
```

- [ ] **Step 2: Run to verify failure** — `.venv/bin/pytest tests/source_access/test_authorize_properties.py -q` → `ModuleNotFoundError: src.source_access`.
- [ ] **Step 3: Implement** `src/source_access/authorize.py` exactly as the Lean definitions (`authorize = min(known(src), min(CLEAR if grant else HIDDEN, pol))`, `meet_all` empty → HIDDEN, `visible` recursive over `Leaf`/`Combine`). Module docstring cites `formal/source_permissions/lean/SourcePermissions/Authorize.lean` and says the property tests are the differential check. `__init__.py` docstring states the gateway contract (spec §3.1).
- [ ] **Step 4: Run** → all pass.
- [ ] **Step 5: Commit** `feat(source-access): authorization core mirroring the Lean spec`.

---

### Task 2: Postgres storage for delegated credentials and connect flows

**Files:**
- Create: `src/models/source_access.py`, `src/repositories/source_user_credentials_pg.py`, `src/repositories/source_oauth_flows_pg.py`, `migrations/versions/0184_source_user_credentials.py`
- Modify: `src/models/__init__.py`, `src/repositories/__init__.py` (`_REGISTRY`, factories, `__all__`), `migrations/shipped_revision_ids.txt`, `scripts/migrate_duckdb_to_pg/__init__.py` (`_PK_COLUMNS`)
- Test: `tests/db_pg/test_source_user_credentials_pg.py`, `tests/db_pg/test_source_oauth_flows_pg.py`

**Interfaces:**
- Produces:
  - Table `source_user_credentials`: `connection_key TEXT`, `user_id TEXT FK users.id ON DELETE CASCADE`, PK (`connection_key`, `user_id`); `access_token_enc BYTEA NOT NULL`, `refresh_token_enc BYTEA NULL`, `expires_at TIMESTAMPTZ NULL`, `scopes TEXT NULL`, `subject TEXT NOT NULL` (Google `sub`), `display_key TEXT NOT NULL` (Google email), `status TEXT NOT NULL DEFAULT 'active'` (`active`|`expired`), `generation INTEGER NOT NULL DEFAULT 1`, `created_at`, `updated_at` (`server_default CURRENT_TIMESTAMP`).
  - Table `source_oauth_flows`: `nonce TEXT PK`, `user_id TEXT FK`, `connection_key TEXT NOT NULL`, `code_verifier_enc BYTEA NOT NULL`, `created_at TIMESTAMPTZ`.
  - `source_user_credentials_repo()` → `SourceUserCredentialsPgRepository` with `upsert(connection_key, user_id, *, access_token, refresh_token, expires_at, scopes, subject, display_key) -> None` (bumps `generation`, sets `status='active'`), `get(connection_key, user_id) -> dict | None` (decrypted `access_token`, `refresh_token`; `None` if undecryptable), `update_tokens(connection_key, user_id, *, access_token, expires_at, refresh_token=None) -> None`, `mark_expired(connection_key, user_id) -> None`, `delete(connection_key, user_id) -> int`, `list_for_user(user_id) -> list[dict]` (no secrets).
  - `source_oauth_flows_repo()` → `SourceOAuthFlowsPgRepository` with `create(nonce, user_id, connection_key, code_verifier) -> None`, `consume(nonce) -> dict | None` (single use: `DELETE … RETURNING`, rows older than 600 s treated as absent).

- [ ] **Step 1: Failing repo tests** — follow `tests/db_pg/test_semantic_health_mutes_pg.py` (`migrate_to_head(cfg)` then repo on `pg_engine`). Cases: upsert→get round-trips decrypted tokens; second upsert bumps `generation` and resets `status`; `mark_expired` sets `status='expired'` and `get` still returns the row with `status`; `list_for_user` never contains token fields; `delete` returns 1 then 0; undecryptable ciphertext → `get` returns `None`; flows `consume` is single-use and expires after 600 s (monkeypatch the clock via a `now` parameter or `freezegun` if present — check `grep -rn freezegun pyproject.toml`).
- [ ] **Step 2:** run `.venv/bin/pytest tests/db_pg/test_source_user_credentials_pg.py tests/db_pg/test_source_oauth_flows_pg.py -q` → fails (module missing).
- [ ] **Step 3:** model + migration (`revision = "0184_source_user_credentials"`, `down_revision = "0183_artifact_search_reindex"`; copy the header and typed vars of `0175_google_group_sync_state.py`), repos using `sa.text` like `mcp_user_oauth_tokens_pg.py`, encryption with `encrypt_secret` / `decrypt_optional(context=f"source_user_credentials.access_token[{connection_key}/{user_id}]")`. Register PG-only (`{PG: (...)}`), add factories and `__all__`, add revision id to `migrations/shipped_revision_ids.txt`, add both composite/nonce PKs to `_PK_COLUMNS`.
- [ ] **Step 4:** run the two test files + `tests/test_repository_registry.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map -q` → pass.
- [ ] **Step 5: Commit** `feat(source-access): encrypted per-user source credentials (PG-only)`.

---

### Task 3: Enforcement mode setting and switch-on gate

**Files:**
- Create: `src/source_access/modes.py`
- Modify: `app/switches.py` (new `Switch`), `docs/feature-flags.md`, `app/api/admin.py` (`_KNOWN_FIELDS` `data_source.bigquery` block ≈ :3581; the configure-save validation; register-table validation), `config/instance.yaml.example` (`bigquery:` block ≈ :729)
- Test: `tests/source_access/test_modes.py`, extend `tests/test_admin_configure_api.py`, `tests/test_switches.py` expectations if it enumerates switches

**Interfaces:**
- Consumes: `src/connection_resolver.py::resolve_source_connection("bigquery")` (default `source_connections` row with `config` JSON), `app.instance_config.get_value`.
- Produces: `def bigquery_enforcement_mode() -> Literal["service", "passthrough"]`, `def is_bigquery_passthrough() -> bool`. Rules: key absent everywhere → `"service"` (existing instances unchanged); a present value outside `{"service","passthrough"}` → treated as `"passthrough"` (fail closed: better a refused read than a wider one) and logged at ERROR; the admin save path refuses unknown values with 422 so that state only arises from a hand-edited file. Test all three.

- [ ] **Step 1: Failing tests** — `test_modes.py`: absent everywhere → `service`; instance.yaml `passthrough` → `passthrough`; default connection row `config.enforcement_mode='passthrough'` wins over instance.yaml `service`; present-but-invalid (`"foo"`) → `passthrough` + error logged. `test_admin_configure_api.py`: saving `enforcement_mode: passthrough` while a `source_type='bigquery' and query_mode='materialized'` row exists → 409 `{"reason": "passthrough_blocked_by_materialized", "tables": [...]}`; saving unknown value → 422; registering a materialized BigQuery table while in passthrough → 409 `{"reason": "local_copy_forbidden", ...}`.
- [ ] **Step 2:** run → fail.
- [ ] **Step 3:** implement `modes.py` (read on every call; resolution order in Global Constraints); `Switch(name="bigquery_enforcement_mode", config_keys=("data_source","bigquery","enforcement_mode"), kind="select", options=("service","passthrough"), default="service", effect="live", category=<the category other data-source switches use>, editable=True, description="Whether BigQuery reads run under each user's own Google credential (passthrough) or the connection's service identity (service).")` following the nearest select example (`nav_style`); `docs/feature-flags.md` row; `_KNOWN_FIELDS` select field with hint text naming the prerequisites (users need `roles/bigquery.jobUser` on the billing project; Agnes Google client registered with the source-connect redirect URI; see `docs/source-permissions.md`); the two 409 gates; `instance.yaml.example` commented key.
- [ ] **Step 4:** run → pass; also `.venv/bin/pytest tests/test_switches.py -q`.
- [ ] **Step 5: Commit** `feat(source-access): BigQuery enforcement mode setting with switch-on gate`.

---

### Task 4: Structured refusals end to end (server, CLI, MCP)

**Files:**
- Create: `src/source_access/refusals.py`
- Modify: `app/main.py` (exception handler next to the `RequiresPostgresBackend` handler ≈ :3902), `cli/error_render.py` (`_ACCESS_POLICY_HINTS`-style map for the new reasons)
- Test: `tests/source_access/test_refusals.py`, `tests/test_cli_error_render.py` (or the existing file that tests `render_error` — find with `git grep -ln "render_error" tests`)

**Interfaces:**
- Produces:

```python
class SourceAccessRefusal(Exception):
    def __init__(self, reason: str, *, connection: str = "bigquery", hint: str | None = None,
                 status_code: int = 403, **extra: object) -> None: ...
    def to_detail(self) -> dict  # {"reason","connection","hint",**extra}
REASONS: frozenset[str]  # the codes in Global Constraints; constructor rejects unknown codes
def connect_url(connection: str) -> str  # "/api/source-credentials/{connection}/connect" joined with public base url
```
- The handler returns `JSONResponse(status_code=exc.status_code, content={"detail": exc.to_detail()})` and writes `log_safe(action="source_access.refused", params={"reason":…, "connection":…, "path": request.url.path})`.

- [ ] **Step 1: Failing tests** — unknown reason raises `ValueError`; `credential_missing` detail includes `connect_url`; handler maps to 403 JSON with `detail.reason`; `cross_source_passthrough_unsupported` → 400; CLI `render_error(403, {"detail": {...credential_missing...}})` output contains `agnes sources connect bigquery`; `protected_in_source` with `columns` renders "retry without: col1, col2 (e.g. SELECT * EXCEPT(col1, col2))".
- [ ] **Step 2–4:** implement, register `source_access.refused` in `CATALOG` (category `read`), run tests + `tests/test_audit_catalog.py`.
- [ ] **Step 5: Commit** `feat(source-access): structured refusals for REST, CLI and MCP`.

---

### Task 5: Credential service — valid token on demand, refresh under lease

**Files:**
- Create: `src/source_access/google_oauth.py`, `src/source_access/credentials.py`, `src/source_access/principal.py`
- Test: `tests/source_access/test_credentials.py`, `tests/source_access/test_principal.py`

**Interfaces:**
- Consumes: Task 2 repos, Task 4 refusals, `connectors/mcp/oauth_client.py::refresh_access_token`, `exchange_code_for_token`, `build_oauth_http_client`, `is_invalid_grant_error`, `TokenSet`; `app.coordination` leases (`coordination().lease_acquire/lease_release`, `default_holder_id()` from `app.coordination.leases`).
- Produces:

```python
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
DATA_SCOPES = ("openid", "email", "https://www.googleapis.com/auth/cloud-platform.read-only")
def google_client_credentials() -> tuple[str, str]  # env GOOGLE_CLIENT_ID/SECRET, refusal source_unavailable if unset
def consent_url(*, state: str, redirect_uri: str, code_challenge: str, login_hint: str | None) -> str
def exchange_code(*, code: str, redirect_uri: str, code_verifier: str) -> TokenSet
def id_token_claims(token_set: TokenSet) -> dict  # verified sub/email/email_verified via google.oauth2.id_token.verify_oauth2_token
def refresh(refresh_token: str) -> TokenSet

@dataclass(frozen=True)
class PassthroughHuman: user_id: str; email: str
def resolve_passthrough_human(user) -> PassthroughHuman
#   dict with id/email -> that user; AgentPrincipal -> the running person (caller_user_id/caller_email; refuse when absent);
#   DataAppViewerPrincipal -> viewer_user_id/viewer_email; SessionPrincipal / None / anything else
#   -> SourceAccessRefusal("principal_unresolvable")

def get_valid_access_token(user_id: str, connection_key: str = "bigquery") -> tuple[str, int]
#   returns (access_token, generation). No row -> credential_missing. status 'expired' -> credential_expired.
#   expires within 60 s -> refresh under lease "source_cred_refresh:{connection_key}:{user_id}",
#   re-read row under the lease; invalid_grant -> mark_expired + audit source_access.token_refresh_failed
#   + credential_expired; transport error -> source_unavailable (502); per (conn,user) 60 s cooldown after failure.
```

- [ ] **Step 1: Failing tests** — principal resolution for each principal type (import the real classes from `app/auth/session_principal.py`); token paths: fresh token returned without HTTP; near-expiry triggers exactly one refresh even with 8 concurrent callers (threads + a fake refresh counting calls); `invalid_grant` marks expired, audits, refuses `credential_expired`, and a second call within cooldown does not call Google; missing row → `credential_missing` with `connect_url`; transport error → `source_unavailable`; `CoordinationUnavailable` → proceed without lease (same fail-open as MCP), still single refresh per process via the in-process lock.
- [ ] **Step 2–4:** implement (sync functions; wrap HTTP with `build_oauth_http_client` usage patterns — if those are async, run them via `anyio.from_thread`/`asyncio.run` the same way the codebase does elsewhere; check `git grep -n "exchange_code_for_token(" app connectors` for a caller to copy). Register `source_access.token_refresh_failed` in `CATALOG`.
- [ ] **Step 5: Commit** `feat(source-access): delegated credential resolution and refresh`.

---

### Task 6: Connect / callback / status / disconnect (REST, web, CLI, MCP)

**Files:**
- Create: `app/auth/source_connect_state.py`, `app/api/source_credentials.py`, `cli/commands/sources.py`
- Modify: `app/main.py` (router), `src/audit_events.py`, `src/audit_posture.py`, `tests/db_pg/test_endpoints_smoke.py` (`KNOWN_UNTESTED` for browser routes with reason; `COVERED_ROUTES` for status/disconnect), `tests/test_documentation_api_triple_surface.py` (`_EXEMPT` for connect/callback with `_OAUTH_CONNECT_BROWSER_REASON`), the parity sweeps' `_PG_ONLY_ROUTE_EXEMPTIONS` for the parameter-free status route, `app/api/mcp/foundation_tools.py` (tool `source_credentials_status` → `GET /api/source-credentials`), `app/api/mcp` tool posture (`MCP_TOOL_POSTURE`), the `/me/connections` web page (find template with `git grep -n "me/connections" app/web`), CLI registration (find how `cli/main.py` registers command groups)
- Test: `tests/test_source_credentials_api.py`, `tests/test_cli_sources.py`, MCP tool test next to existing foundation tool tests

**Interfaces:**
- Consumes: Tasks 2, 4, 5.
- Produces routes (all require an authenticated Agnes user; PG-only):
  - `GET /api/source-credentials/{connection}/connect` → 302 to Google consent. Only `connection == "bigquery"` in Phase 1 (else 404). Creates flow (nonce + PKCE verifier stored encrypted), signs state `{connection, user_id, nonce}`, `login_hint` = the user's email.
  - `GET /api/source-credentials/callback` → verifies state, consumes flow (single use), exchanges code, verifies id_token; **`email` must equal the Agnes user's email case-insensitively and `email_verified` true, else `identity_mismatch`** (redirect with error code, nothing stored); stores credential (`subject`=sub, `display_key`=email); audit `source_access.connect`; 303 to `/me/connections?connected=bigquery`. Upstream `error` → fixed banner code, never echoed.
  - `GET /api/source-credentials` → `[{"connection":"bigquery","connected":bool,"status":..., "display_key":..., "updated_at":..., "required": is_bigquery_passthrough()}]`.
  - `DELETE /api/source-credentials/{connection}` → revoke at Google (`https://oauth2.googleapis.com/revoke`, best effort) + delete row; audit `source_access.disconnect`; 204.
  - Redirect URI = public base URL (`app/auth/public_url.py::public_base_url`) + `/api/source-credentials/callback`; unset public URL → error redirect `public_url_unset` (mirror MCP behaviour).
  - CLI: `agnes sources status [--json]`, `agnes sources connect bigquery` (prints the URL, opens browser when interactive), `agnes sources disconnect bigquery`.
  - MCP tool `source_credentials_status` (read-only).

- [ ] **Step 1: Failing tests** — state tamper → error redirect `state_invalid`, no flow consumed; replayed state → `flow_consumed`; identity mismatch → nothing stored + audit-free; happy path stores encrypted tokens (mock Google token + id_token verification) and redirects; status never returns tokens; disconnect deletes and calls revoke (mock); unauthenticated connect → login redirect; DuckDB app-state backend → typed 501 (use the parity helper); CLI status renders connected/required; MCP tool returns the status JSON.
- [ ] **Step 2–4:** implement; add posture entries (`POSTURE["DELETE /api/source-credentials/{connection}"]="source_access.disconnect"`, `READ_POSTURE["GET /api/source-credentials/callback"]="source_access.connect"`, `READ_POSTURE["GET /api/source-credentials/{connection}/connect"]="exempt:ui_support"`, `READ_POSTURE["GET /api/source-credentials"]="exempt:self"`); catalog `source_access.connect`, `source_access.disconnect`. Run the new tests + `tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py` + the smoke file's `test_every_route_is_covered_or_excluded`.
- [ ] **Step 5: Commit** `feat(source-access): connect Google for BigQuery passthrough (REST, web, CLI, MCP)`.

---

### Task 7: Per-user BigQuery access and error mapping

**Files:**
- Create: `src/source_access/bigquery.py`
- Test: `tests/source_access/test_bigquery_access.py`

**Interfaces:**
- Consumes: `connectors/bigquery/access.py::BqAccess`, `BqProjects`, `get_bq_access().projects` (projects only — never its client), Tasks 4 & 5.
- Produces:

```python
def user_bq_access(user) -> BqAccess
#   human = resolve_passthrough_human(user); token, gen = get_valid_access_token(human.user_id)
#   BqAccess(get_bq_access().projects,
#            client_factory=lambda p: bigquery.Client(project=p.billing, credentials=Credentials(token),
#                                                     client_options=ClientOptions(quota_project_id=p.billing)),
#            duckdb_session_factory=_forbidden_duckdb_session)   # raises passthrough_path_unsupported
#   Never cached across requests.
def map_bigquery_error(exc: Exception, *, object_hint: str | None = None) -> SourceAccessRefusal | None
#   google.api_core.exceptions.Forbidden / 403 accessDenied -> protected_in_source(object=..., columns=[...parsed...])
#   Unauthorized / 401 -> credential_expired ; ServiceUnavailable / transport -> source_unavailable ; else None
```

- [ ] **Step 1: Failing tests** — `test_user_bq_access_is_per_credential`: two users with different tokens → two `BqAccess` whose clients carry different `credentials.token`, and calling twice for the same user builds a fresh client each time; `duckdb_session()` raises `SourceAccessRefusal("passthrough_path_unsupported")`; `test_policy_tag_denial_maps_to_protected_in_source` with the real BigQuery message shape recorded in the sandbox (`Access Denied: ... Policy tag ... on column zdenek-databricks.src_hr.employees.ssn` → `columns == ["ssn"]`; store the message text in the test as a fixture string, project id replaced by `example-project`); 401 → `credential_expired`; unrelated 400 → `None`.
- [ ] **Step 2–4:** implement; run.
- [ ] **Step 5: Commit** `feat(source-access): per-request BigQuery access under the user's credential`.

---

### Task 8: `/api/query` and remote-select passthrough (the TEAG-114 path)

**Files:**
- Modify: `app/api/query.py` — `run_catalog_query` (≈1954–2598), `_bq_quota_and_cap_guard` (≈4729) to accept an injected `bq`, `run_remote_select_to_arrow` (≈4992–5356)
- Test: `tests/source_access/test_query_passthrough.py` (reuse fixtures from `tests/test_query_remote_rewrite.py` and `tests/test_access_policy_bigquery.py`: `_register_bq_remote`, `_register_local`, `_set_bq_project`, `stub_bq_for_endpoint`, `_FakeBqAccess`, `_RecordingStubAnalytics`)

**Behaviour (only when `is_bigquery_passthrough()` and `dry_run_set` is non-empty):**
1. `bq = user_bq_access(user)` before the cost guard; pass it into `_bq_quota_and_cap_guard` so the dry run runs with the user's credential (permission errors surface before execution via `map_bigquery_error`).
2. Plan with `_bq_remote_execution_plan`; if `did_rewrite` is false → `SourceAccessRefusal("cross_source_passthrough_unsupported", status_code=400, hint="Query BigQuery tables on their own; joins with local tables are not available when BigQuery runs under your own identity.")`.
3. Policied branch: `_execute_policied_remote_bq(..., bq=<user bq>)`.
4. Non-policied: execute `run_bq_query_to_arrow(bq, f"SELECT * FROM ({inner_sql}) AS _bqq_outer LIMIT {limit+1}", labels=job_labels_for(user, "query"), timeout_s=…)` and shape with `_arrow_table_to_rows`; **never** `analytics.execute` for this statement; the `_looks_like_bq_rewrite_parse_error` fallback is disabled (raise).
5. Map BigQuery exceptions with `map_bigquery_error`; unmapped exceptions keep today's 400 `Query error:` handling.
6. Audit `query.remote` params gain `"credential": "delegated"` and the BigQuery job id from `job_info`.
7. `run_remote_select_to_arrow`: same rules (user bq, no ATTACH fallback, cross-source refusal).
- In `service` mode nothing changes (assert byte-identical behaviour with existing tests).

- [ ] **Step 1: Failing tests** — `test_passthrough_without_credential_refuses` (403 `credential_missing`, no call on the service `get_bq_access().client()` — assert via a fake that raises if used); `test_passthrough_executes_with_user_client_not_analytics` (the `_RecordingStubAnalytics` records no `bigquery_query(` execution; the user fake client received the inner SQL + LIMIT); `test_cross_source_join_refused_in_passthrough`; `test_parse_error_does_not_fall_back_in_passthrough`; `test_dry_run_uses_user_credential`; `test_agent_principal_uses_running_person_credential` (shared agent run by a caller → the caller's credential; owner-run/scheduled → the owner's), `test_service_pat_principal_refused` (data-app owner-mode service PAT / agent PAT → principal_unresolvable); `test_session_principal_refused`; `test_service_mode_unchanged` (run a representative existing remote-query test under `service`); `test_policied_remote_uses_user_bq`; `test_remote_select_passthrough_rules`.
- [ ] **Step 2–4:** implement minimal branches with a single helper `_passthrough_bq_or_none(user) -> BqAccess | None` so the mode check exists in one place; run the new file plus `tests/test_query_remote_rewrite.py tests/test_access_policy_bigquery.py tests/test_api_query_guardrail.py tests/test_bq_cost_guardrail.py tests/test_remote_select_bq_labels.py tests/test_bq_job_labels_injection.py -q`.
**Added by controller ruling (review of Task 5):** agent sessions started through an **agent PAT** must not read passthrough BigQuery with the owner's credential.
- Persist the originating credential kind on `chat_sessions` at creation (Postgres-only column via Alembic `0183_…`; values `session` | `user_pat` | `agent_pat` | `schedule` | `slack` | `telegram` | `delegation`), taken server-side from the authenticated request (`request.state.token_payload["typ"]` as `_trigger_kind_for_request` does) — creation sites include `app/api/agent_runtime.py` (~:700 `/responses`), `app/api/agent_sessions.py` (~:487 `/sessions`), `app/worker/kinds.py` (background), Slack/Telegram entry points, and delegation (`app/chat/manager.py` ~:7008+, child copies the parent's origin).
- In the passthrough branch, before fetching a credential, resolve the request's chat session (from `AgentPrincipal.session_id`, or the `chat_session_id` the chat/mcp-oauth session token carries) and refuse `principal_unresolvable` when its origin is `agent_pat` (also when a passthrough-mode agent run mints a plain owner `typ=session` token — `app/api/broker.py::_mint_identity_jwt` ~:668-686, `app/.../kai.py` ~:925-950 — the check must key on the session, not on the principal type).
- Plain user PATs, interactive sessions and scheduled runs by the owner remain the person.
- Tests: agent-PAT-started session → refused (both AgentPrincipal and plain session-token paths); interactive owner session → allowed; delegated child of an agent-PAT session → refused.
- Every call site passes the user object exactly as auth produced it (never a rebuilt `{"id","email"}` dict — it would drop the `pat_kind`/`pat_scope` markers); add one test that goes through the real `get_current_user` dependency.

**Added by controller ruling (measured on the sandbox):** a token with only `cloud-platform.read-only` cannot call `jobs.insert` (what `client.query()` uses by default, and what `run_bq_query_to_arrow` and `_bq_dry_run_bytes` use). In passthrough:
- execute ONLY through `src/source_access/bigquery.py::run_user_query_to_arrow` (jobs.query, `api_method="QUERY"`, `maximum_bytes_billed` = the configured remote-scan cap) — also for the policied branch (query parameters are supported);
- do NOT run `_bq_dry_run_bytes` (jobs.query dry runs return no byte count); keep `check_daily_budget` before execution and record the job's `total_bytes_processed` after it;
- map BigQuery `bytesBilledLimitExceeded` to the existing 400 `remote_scan_too_large` detail shape (with `limit_bytes`; `scan_bytes` unknown → omit or null, document it);
- test: passthrough never calls `_bq_dry_run_bytes` nor `bq.client().query(` without `api_method="QUERY"`.

- [ ] **Step 5: Commit** `feat(source-access): run /api/query BigQuery reads under the user's credential in passthrough`.

---

### Task 9: v2 sample, scan and estimate

**Files:**
- Modify: `app/api/v2_sample.py` (`sample`, `build_sample`, `_fetch_bq_sample`, `_sample_is_cacheable`), `app/api/v2_scan.py` (`scan_endpoint`, `scan_estimate_endpoint`, `run_scan`, `estimate`)
- Test: `tests/source_access/test_v2_passthrough.py` (reuse `tests/test_v2_sample.py`, `tests/test_v2_scan*.py`, `tests/test_bq_scan_streaming.py` fakes)

**Behaviour in passthrough, for BigQuery rows with `query_mode != 'materialized'`:**
- Sample: fetch via `run_bq_query_to_arrow(user_bq, "SELECT * FROM `data.ds.tbl` LIMIT n")` (reuse the existing SQL builder), **not** `duckdb_session`; `_sample_is_cacheable` returns `False` (no cache read or write).
- Scan (table form and `from_query` touching BigQuery): refuse `local_copy_forbidden` with hint "Use `agnes query` — results from this source are not stored on your machine." (spec §4 / map ticket 12).
- Estimate: refused `local_copy_forbidden` in passthrough (controller ruling: it serves snapshots only; jobs.query dry runs return no byte count).
- Schema (`v2_schema`) stays on the service metadata path in Phase 1 (metadata, not rows) — add a code comment pointing to Phase 2.

- [ ] **Step 1: Failing tests** — `test_sample_uses_user_client_and_no_duckdb`, `test_sample_cache_bypassed_in_passthrough` (user A then user B get their own fake rows), `test_scan_refused_local_copy_forbidden` (both forms), `test_estimate_uses_user_credential`, `test_service_mode_sample_still_cached`.
- [ ] **Step 2–4:** implement; run with the reused test files.
- [ ] **Step 5: Commit** `feat(source-access): v2 sample/scan/estimate in BigQuery passthrough`.

---

### Task 10: Remaining readers refuse, and the backstop

**Files:**
- Modify: `app/api/mcp_per_table.py` (`query_table` ≈126), `app/api/query_hybrid.py` (`hybrid_query` ≈43), `app/api/admin.py` (policy preview/COUNT helpers ≈10600–11840 — find every `SELECT * … LIMIT` / `COUNT(*)` over master views with `git grep -n "_count_through_relation\|preview" app/api/admin.py app/api/access.py`), `app/api/access.py` (`_count_through_relation` ≈2176), `app/api/attachments.py` (≈111/204), `src/db.py` (`_reattach_remote_extensions` ≈3119–3135), `src/ducklake_session.py` (`_attach_remote_read_sources`, `_refresh_bq_secrets` ≈414/442/552)
- Test: `tests/source_access/test_passthrough_other_paths.py`, `tests/source_access/test_backstop.py`

**Behaviour in passthrough:**
- Each listed endpoint, when the target is a BigQuery remote row (or the hybrid request registers any BigQuery sub-query), raises `passthrough_path_unsupported` with a hint naming the supported path (`/api/query` or the MCP `query` tool). Admin previews say "preview runs under the service identity; not available in passthrough — use the query editor as the target user".
- Backstop: `_reattach_remote_extensions` and the DuckLake reader skip creating the BigQuery secret and ATTACH when `is_bigquery_passthrough()` (log once per process at INFO); the orchestrator rebuild path (`src/orchestrator.py:1777`) is unchanged (metadata to build views). Result: any read of a BigQuery master view on the analytics connection errors instead of reading as the service identity.

- [ ] **Step 1: Failing tests** — one refusal test per endpoint; `test_backstop_no_bq_secret_on_read_connection` (patch `get_metadata_token` to fail the test if called; open `get_analytics_db_readonly()` in passthrough; assert no `bq_secret_` in `duckdb_secrets()`); same for DuckLake reader (use the existing DuckLake test fixture — `git grep -ln get_ducklake_read tests`); `test_backstop_inactive_in_service_mode`.
- [ ] **Step 2–4:** implement; run with `tests/test_mcp_per_table*.py tests/test_query_hybrid*.py` and DuckLake reader tests.
- [ ] **Step 5: Commit** `feat(source-access): refuse unsupported BigQuery readers and remove the service ATTACH in passthrough`.

---

### Task 11: Static guard — no BigQuery service transport outside the allowlist

**Files:**
- Create: `tests/source_access/test_no_service_bq_transport_guard.py`

**Behaviour:** AST-scan `app/`, `src/`, `connectors/`, `services/` for calls to `get_metadata_token`, `get_bq_access`, `.duckdb_session(`, `bigquery_query(` string literals, and `bigquery.Client(`; compare with a frozen allowlist of today's call sites (file:function) captured in the test with a one-line reason each ("service mode only", "metadata", "orchestrator rebuild"). A new call site fails the test with a message pointing at `src/source_access/` and the spec §3.1.

- [ ] **Step 1:** write the guard with the allowlist computed now (`git grep -n` each symbol; record functions, not line numbers).
- [ ] **Step 2:** verify it passes; then add a temporary call in a scratch module under `app/` and confirm it fails; remove it.
- [ ] **Step 3: Commit** `test(source-access): guard against new service-identity BigQuery transports`.

---

### Task 12: Sandbox e2e, formal mapping, docs, changelog

**Files:**
- Create: `tests/e2e/source_permissions/__init__.py`, `tests/e2e/source_permissions/test_bigquery_passthrough_e2e.py`, `docs/source-permissions.md`, `changelog.d/source-permissions-bigquery-passthrough.md`
- Modify: `formal/source_permissions/SourceAccess.tla` (header: map `Arm`/`Execute`/`Expire` to `src/source_access/bigquery.py::user_bq_access`, `app/api/query.py::run_catalog_query`, `src/source_access/credentials.py::get_valid_access_token`), `formal/source_permissions/README.md`, `docs/DEPLOYMENT.md` (redirect URI `/api/source-credentials/callback` on the Google client; mark the client Trusted in Google Workspace so session control does not kill refresh tokens; users need `roles/bigquery.jobUser` on the billing project and read access to the data), `docs/DATA_SOURCES.md` (BigQuery → enforcement modes), `docs/api-reference.md`, `app/user_docs/connect-your-tools.md`, `config/instance.yaml.example` (if not done in Task 3)

**E2E (skipped unless `AGNES_E2E_BQ_SANDBOX_PROJECT` is set; tokens minted with `gcloud auth print-access-token --impersonate-service-account=agnes-t-<persona>@<project>.iam.gserviceaccount.com`, injected into `source_user_credentials` for seeded users; mode set to passthrough; project/billing = the sandbox project):**
- Every persona × query row of `docs/superpowers/maps/source-permissions/sandbox/bigquery/expected-matrix.json` through `run_catalog_query` (row counts and names match).
- `SELECT *` on `dv_general.v_employees` as `finance` → `protected_in_source` with `columns` containing `ssn`; retry with `EXCEPT(salary, ssn)` → 3 rows.
- Concurrency control: 60 mixed requests, 8 threads → zero cross-persona results.
- Expired credential (mark expired) → `credential_expired`, and the service `get_bq_access().client()` is never called (patch to raise).

- [ ] **Step 1:** write the e2e test; run it against the sandbox (`AGNES_E2E_BQ_SANDBOX_PROJECT=zdenek-databricks`) and paste the summary into the PR body.
- [ ] **Step 2:** formal header + `formal/run_tlc.sh formal/source_permissions` all PASS; `cd formal/source_permissions/lean && lake build` succeeds.
- [ ] **Step 3:** docs + changelog fragment (`### Added` — "BigQuery can run in `passthrough` enforcement mode: …"); run `tests/test_changelog_integrity.py tests/test_document_links.py`.
- [ ] **Step 4: Commit** `docs(source-access): BigQuery passthrough docs, e2e and formal mapping`.

---

## Verification gates (every task)

1. Implementer (`agnes-builder`) — TDD per the steps, commits.
2. Independent verifier (fresh subagent) — re-runs the task's tests and the listed neighbours, reads the diff against this plan and the spec, tries to break the Review Focus items, reports blocking findings; the implementer fixes before the next task starts.
3. After Task 12: `scripts/verify_syncmap.py`, `--lane impacted`, `/agnes-review --adversarial` on the branch, draft PR, CI green (`formal-models` included), then ready.
