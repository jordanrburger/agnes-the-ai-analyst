# Session Telemetry Ingest — Part 2 (endpoint, tokens, ownership) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Accept Claude Code and Codex telemetry at `POST /api/otlp/v1/{signal}`, attribute each session to an Agnes account, keep the raw batch for 7 days, and give admins REST, CLI and MCP operations for ingest status and client identities.

**Architecture:** One ingest service (`src/session_telemetry/ingest.py`) owns a request: decode, map, resolve owners, then write the raw batch, identities and events in one database transaction through Part 1's `append_in`. A thin FastAPI route in `app/api/otlp.py` handles transport (auth with the new `telemetry` token scope, size cap, concurrency slots, status codes). Admin routes, CLI commands and MCP tools sit on new repository methods. Purge and retention join the existing paths.

**Tech Stack:** FastAPI, SQLAlchemy 2 on Postgres 16, `opentelemetry-proto`, typer (CLI), the repo's MCP foundation-tool registry.

**Spec:** `docs/superpowers/specs/2026-10-03-session-telemetry-ingest-design.md`
**Builds on:** Part 1, PR keboola/agnes-the-ai-analyst#3372 (`src/session_telemetry/*`, `src/repositories/client_sessions_pg.py`, migration `0197_client_sessions`). Start this plan only after #3372 has merged; branch from `main`.

## Global Constraints

- Postgres only. Every new route resolves `client_sessions_repo()` (or raises `RequiresPostgresBackend("session_telemetry")`) so a DuckDB app-state instance answers the typed `501` (`{"error": "requires_postgres_backend"}`).
- No comments in added or changed lines. Docstrings only where the program consumes them (route, MCP tool, CLI command).
- No new environment variables. Fixed values live as module constants: body cap `8 * 1024 * 1024` bytes after decompression, `8` concurrent requests per process, `5` seconds slot wait, `Retry-After: 5`, raw batches kept `7` days.
- The endpoint has no feature switch; it stores nothing for a request without a valid token.
- A `telemetry`-scoped token is accepted on `/api/otlp/v1/*` only and refused everywhere else; it is the only scope that may be minted without an expiry.
- Owner order (spec, "Whose session it is"): person token → `token` (verified); shared token + resource `agnes.user` matching an account e-mail → `management` (claimed); shared token + client `user.email` matching an account e-mail → `client` (claimed); identity assigned by an admin → `admin` (assigned); otherwise unassigned.
- Status codes: `200` stored (or discarded metrics / unknown service), `400` undecodable, `401` no valid token, `413` too large, `415` not protobuf, `501` DuckDB backend, `503` busy or database unavailable (with `Retry-After: 5`). Never a `500` for a malformed body.
- Each new route: audit posture, OpenAPI path documented in `docs/api-reference.md`, smoke coverage on both backends, REST × CLI × MCP classification in `tests/test_documentation_api_triple_surface.py`.
- One `changelog.d/<slug>.md` fragment; new user-visible terms go into `GLOSSARY.md`.
- Locally run only the tests a diff touches; the full suite runs in CI on the draft PR.

## Review Focus

1. **A burst of large bodies after an outage.** Many clients reconnect at once with 4 MB batches; memory must stay bounded and excess requests get `503` + `Retry-After`, not a crash. Pinned by the slot test in Task 4 and the Linux measurement in Task 8.
2. **A shared token claiming someone else's e-mail.** The session is stored as claimed, shown as such, and replaced when the real person's token or upload arrives. Pinned by the ownership tests in Task 2 and the conflict test in Task 3.
3. **A `telemetry` token used against another API.** It must get `401` everywhere except the OTLP routes. Pinned by the scope tests in Task 1.
4. **A request mixing a valid session with one owned by a different verified person.** The valid session is stored, the conflicting one skipped and counted, and the request still answers `200`. Pinned by Task 3.
5. **An admin assigning an identity that already has sessions.** Existing unassigned or admin-assigned sessions of that identity move to the account; claimed and verified sessions are not moved. Pinned by Task 5 and by `test_assigning_an_identity_does_not_move_a_claimed_session`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/session_telemetry/transcript.py` | (modify) clamp token counts |
| `src/repositories/client_sessions_pg.py` | (modify) reject `replace_source="file"` on telemetry; identity, batch, status, assignment, purge and prune methods |
| `app/auth/pat_resolver.py` | (modify) `TELEMETRY_SCOPE`, `allow_telemetry_scope` |
| `app/api/tokens.py` | (modify) a `telemetry` token may omit its expiry |
| `src/session_telemetry/ownership.py` | identities and owner resolution from decoded records |
| `src/session_telemetry/ingest.py` | one request: decode, map, own, write |
| `app/api/otlp.py` | the OTLP routes |
| `app/api/admin_telemetry_ingest.py` | admin status and identity routes |
| `app/main.py` | (modify) register the two routers |
| `cli/commands/admin_usage.py` | (modify) four commands in the `agnes admin telemetry` group |
| `app/api/mcp/foundation_tools.py` | (modify) four admin tools |
| `src/audit_events.py`, `src/audit_posture.py` | (modify) actions and postures |
| `src/session_purge.py`, `src/audit_retention.py`, `app/api/admin.py` | (modify) purge and retention |
| tests as named in each task | |

---

### Task 1: Carried fixes and the `telemetry` token scope

**Files:**
- Modify: `src/session_telemetry/transcript.py` (token counts through `as_count`)
- Modify: `src/repositories/client_sessions_pg.py` (`_validate`)
- Modify: `app/auth/pat_resolver.py`
- Modify: `app/api/tokens.py`
- Test: `tests/test_session_telemetry_transcript.py`, `tests/db_pg/test_client_sessions_pg.py`, `tests/test_telemetry_token_scope.py`

**Interfaces:**
- Produces: `TELEMETRY_SCOPE = "telemetry"` in `app/auth/pat_resolver.py`; `resolve_token_to_user(..., allow_telemetry_scope: bool = False)`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_session_telemetry_transcript.py`:

```python
def test_negative_and_huge_token_counts_are_clamped():
    line = {
        "type": "assistant",
        "uuid": "a1",
        "sessionId": "s1",
        "timestamp": "2026-10-04T08:00:00Z",
        "requestId": "req_1",
        "message": {"id": "msg_1", "model": "m", "content": [], "usage": {"input_tokens": -5, "output_tokens": 2**70, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 4}},
    }
    _, _, events = events_from_transcript([line])
    usage = next(e for e in events if e.kind == "usage")
    assert usage.input_tokens == 0
    assert 0 <= usage.output_tokens < 2**63
```

In `tests/db_pg/test_client_sessions_pg.py`:

```python
def test_a_telemetry_write_cannot_remove_file_rows(repo):
    with pytest.raises(ValueError):
        repo.append(_turn(), source="telemetry", received_at=T0, replace_source="file")
```

New `tests/test_telemetry_token_scope.py`:

```python
from fastapi.testclient import TestClient

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.pat_resolver import TELEMETRY_SCOPE, resolve_token_to_user


def _telemetry_token(seeded):
    analyst = seeded["users"]["analyst"]
    return mint_pat(analyst["id"], analyst["email"], CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None)).token


def test_a_telemetry_token_may_omit_its_expiry(seeded_app):
    assert _telemetry_token(seeded_app)


def test_any_other_scope_still_must_expire(seeded_app):
    import pytest
    from fastapi import HTTPException

    analyst = seeded_app["users"]["analyst"]
    with pytest.raises(HTTPException) as exc:
        mint_pat(analyst["id"], analyst["email"], CreateTokenRequest(name="x", scope="general", expires_in_days=None))
    assert exc.value.status_code == 400


def test_the_resolver_refuses_a_telemetry_token_unless_asked(seeded_app):
    token = _telemetry_token(seeded_app)
    user, reason = resolve_token_to_user(None, token)
    assert user is None and reason == "pat_scope_forbidden"
    user, reason = resolve_token_to_user(None, token, allow_telemetry_scope=True)
    assert user is not None and reason is None


def test_a_telemetry_token_gets_401_on_ordinary_routes(seeded_app):
    client = TestClient(seeded_app["app"])
    token = _telemetry_token(seeded_app)
    for path in ("/api/me", "/api/catalog", "/api/admin/sessions/list"):
        assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 401, path


def test_only_the_otlp_module_asks_for_the_telemetry_scope():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    callers = sorted(
        str(p.relative_to(root))
        for p in [*root.glob("app/**/*.py"), *root.glob("src/**/*.py")]
        if re.search(r"allow_telemetry_scope\s*=\s*True", p.read_text())
    )
    assert callers == ["app/api/otlp.py"]
```

Look at how `seeded_app` exposes users and the app in `tests/conftest.py` and adjust the dictionary keys in the helper to that fixture's real shape; keep the assertions.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_telemetry_token_scope.py tests/test_session_telemetry_transcript.py tests/db_pg/test_client_sessions_pg.py -q`
Expected: FAIL (`ImportError: TELEMETRY_SCOPE`, clamp and `ValueError` assertions).

- [ ] **Step 3: Implement**

`src/session_telemetry/transcript.py`: replace the local `_int` used for the four usage counts with `as_count` from `src.session_telemetry.events` (the helper Part 1's hardening added), so counts are clamped to `0 <= n < 2**63`. If `as_count` does not cap the upper bound, add `min(value, 2**63 - 1)` inside it and keep both mappers on it.

`src/repositories/client_sessions_pg.py`, inside `_validate(events, source)` (extend its signature to `_validate(events, source, replace_source=None)` and pass it from `append` and `append_in`):

```python
    if source == "telemetry" and replace_source == "file":
        raise ValueError("a telemetry write cannot replace file rows")
```

`app/auth/pat_resolver.py`: add the constant next to the data-app prefixes, the keyword to `resolve_token_to_user`, and the refusal next to the data-app checks:

```python
TELEMETRY_SCOPE = "telemetry"
```

```python
    allow_telemetry_scope: bool = False,
```

```python
    if scope == TELEMETRY_SCOPE and not allow_telemetry_scope:
        return None, "pat_scope_forbidden"
```

`app/api/tokens.py`, in `mint_pat`, let only this scope skip the expiry and mint with `omit_exp=True` and `expires_at=None` (the pattern `app/api/data_apps.py::_mint_service_token` already uses):

```python
    if payload.expires_in_days is None and payload.ttl_seconds is None and payload.scope != TELEMETRY_SCOPE:
        raise HTTPException(
            status_code=400,
            detail=f"A token must expire: set expires_in_days (at most {_MAX_PAT_TTL_DAYS})",
        )
```

and where the delta is computed:

```python
    never_expires = payload.scope == TELEMETRY_SCOPE and payload.expires_in_days is None and payload.ttl_seconds is None
```

Pass `omit_exp=never_expires` to `create_access_token`, use `expires_at=None` in `repo.create(...)` when `never_expires`, and return `expires_at=""` in that case if `CreateTokenResponse.expires_at` is a non-optional string (keep its type; check the model).

- [ ] **Step 4: Run them to see them pass**

Run: same command as Step 2, plus `.venv/bin/pytest tests/test_data_app_service_scope.py tests/test_mcp_transport_auth_parity.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/transcript.py src/repositories/client_sessions_pg.py app/auth/pat_resolver.py app/api/tokens.py tests/test_telemetry_token_scope.py tests/test_session_telemetry_transcript.py tests/db_pg/test_client_sessions_pg.py
git commit -m "feat(session-telemetry): telemetry token scope; clamp file token counts"
```

---

### Task 2: Identities and owner resolution

**Files:**
- Create: `src/session_telemetry/ownership.py`
- Modify: `src/repositories/client_sessions_pg.py` (`upsert_identity_in`)
- Test: `tests/test_session_telemetry_ownership.py`, `tests/db_pg/test_client_sessions_pg.py`

**Interfaces:**
- Consumes: `LogRecord`, `Span` (Part 1 `otlp.py`); `Owner` (Part 1 repository).
- Produces:
  - `@dataclass(frozen=True) class ClientIdentity: kind: str; value: str` with kinds `account`, `email`, `install`.
  - `@dataclass(frozen=True) class SessionClaims: client: str; client_session_id: str; identity: ClientIdentity | None; management_email: str | None; client_email: str | None`.
  - `claims_from_logs(records: Iterable[LogRecord]) -> dict[tuple[str, str], SessionClaims]` and `claims_from_spans(spans: Iterable[Span]) -> dict[tuple[str, str], SessionClaims]`.
  - `resolve_owner(token_user: dict, claims: SessionClaims, *, user_by_email: Callable[[str], dict | None], assigned_user_id: str | None) -> Owner`.
  - Repository: `upsert_identity_in(conn, identity: ClientIdentity, seen_at: datetime) -> tuple[str, str | None]` returning `(identity_id, assigned_user_id)`.

Identity attributes (measured): Claude Code `user.account_uuid`, `user.email`, `user.id` (install id) on log records and spans; Codex `user.account_id`, `user.email` on log records. The strongest present wins: account, then e-mail, then install. `agnes.user` is a resource attribute.

- [ ] **Step 1: Write the failing tests**

```python
from src.repositories.client_sessions_pg import Owner
from src.session_telemetry.otlp import LogRecord
from src.session_telemetry.ownership import ClientIdentity, SessionClaims, claims_from_logs, resolve_owner

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
SERVICE = {"id": "u-fleet", "email": "fleet@service.local", "kind": "service"}
USERS = {"anna@example.com": PERSON, "jane@example.com": {"id": "u-jane", "email": "jane@example.com", "kind": "human"}}


def _claims(**kw):
    base = {"client": "claude_code", "client_session_id": "s1", "identity": ClientIdentity("install", "i1"), "management_email": None, "client_email": None}
    base.update(kw)
    return SessionClaims(**base)


def test_a_person_token_is_verified():
    assert resolve_owner(PERSON, _claims(management_email="jane@example.com"), user_by_email=USERS.get, assigned_user_id=None) == Owner("u-anna", "token", None)


def test_a_shared_token_with_a_management_e_mail_is_claimed():
    owner = resolve_owner(SERVICE, _claims(management_email="Jane@Example.com"), user_by_email=lambda e: USERS.get(e.lower()), assigned_user_id=None)
    assert (owner.user_id, owner.source) == ("u-jane", "management")


def test_a_shared_token_falls_back_to_the_client_e_mail():
    owner = resolve_owner(SERVICE, _claims(client_email="anna@example.com"), user_by_email=USERS.get, assigned_user_id=None)
    assert (owner.user_id, owner.source) == ("u-anna", "client")


def test_an_unknown_e_mail_falls_back_to_the_admin_assignment():
    owner = resolve_owner(SERVICE, _claims(client_email="nobody@example.com"), user_by_email=USERS.get, assigned_user_id="u-jane")
    assert (owner.user_id, owner.source) == ("u-jane", "admin")


def test_nothing_known_is_unassigned():
    owner = resolve_owner(SERVICE, _claims(), user_by_email=USERS.get, assigned_user_id=None)
    assert owner == Owner(None, None, None)


def _record(attrs, resource=None, service="claude-code"):
    return LogRecord(service=service, resource={"service.name": service, **(resource or {})}, attrs=attrs, time_ns=1)


def test_claims_pick_the_strongest_identity_and_the_management_attribute():
    records = [
        _record({"session.id": "s1", "event.name": "user_prompt", "user.id": "install-1", "user.email": "anna@example.com", "user.account_uuid": "acc-1"}, {"agnes.user": "jane@example.com"}),
        _record({"conversation.id": "c1", "event.name": "codex.user_prompt", "user.email": "jane@example.com"}, service="codex_exec"),
    ]
    claims = claims_from_logs(records)
    assert claims[("claude_code", "s1")].identity == ClientIdentity("account", "acc-1")
    assert claims[("claude_code", "s1")].management_email == "jane@example.com"
    assert claims[("claude_code", "s1")].client_email == "anna@example.com"
    assert claims[("codex", "c1")].identity == ClientIdentity("email", "jane@example.com")
```

In `tests/db_pg/test_client_sessions_pg.py`:

```python
def test_an_identity_is_stored_once_and_reports_its_assignment(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        first = repo.upsert_identity_in(conn, ClientIdentity("email", "a@example.com"), T0)
        second = repo.upsert_identity_in(conn, ClientIdentity("email", "a@example.com"), T0 + timedelta(hours=1))
    assert first[0] == second[0] and first[1] is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_ownership.py tests/db_pg/test_client_sessions_pg.py -k "identity or owner or claims or token" -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**

`src/session_telemetry/ownership.py`:

```python
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from src.repositories.client_sessions_pg import Owner
from src.service_accounts import is_service_account
from src.session_telemetry.codex import is_codex
from src.session_telemetry.events import as_id
from src.session_telemetry.otlp import LogRecord, Span

_CLAUDE = "claude-code"


@dataclass(frozen=True)
class ClientIdentity:
    kind: str
    value: str


@dataclass(frozen=True)
class SessionClaims:
    client: str
    client_session_id: str
    identity: ClientIdentity | None
    management_email: str | None
    client_email: str | None


def _email(value: Any) -> str | None:
    text = as_id(value)
    return text.strip().lower() if text and "@" in text else None


def _identity(attrs: dict[str, Any]) -> ClientIdentity | None:
    for kind, keys in (("account", ("user.account_uuid", "user.account_id")), ("email", ("user.email",)), ("install", ("user.id",))):
        for key in keys:
            value = as_id(attrs.get(key))
            if value:
                return ClientIdentity(kind, value.lower() if kind == "email" else value)
    return None


def _claim(client: str, sid: str, attrs: dict[str, Any], resource: dict[str, Any]) -> SessionClaims:
    return SessionClaims(client, sid, _identity(attrs), _email(resource.get("agnes.user")), _email(attrs.get("user.email")))


def _merge(found: dict[tuple[str, str], SessionClaims], claim: SessionClaims) -> None:
    key = (claim.client, claim.client_session_id)
    current = found.get(key)
    if current is None:
        found[key] = claim
        return
    found[key] = SessionClaims(
        claim.client,
        claim.client_session_id,
        current.identity or claim.identity,
        current.management_email or claim.management_email,
        current.client_email or claim.client_email,
    )


def claims_from_logs(records: Iterable[LogRecord]) -> dict[tuple[str, str], SessionClaims]:
    found: dict[tuple[str, str], SessionClaims] = {}
    for record in records:
        if record.service == _CLAUDE:
            sid, client = as_id(record.attrs.get("session.id")), "claude_code"
        elif is_codex(record.service):
            sid, client = as_id(record.attrs.get("conversation.id")), "codex"
        else:
            continue
        if sid:
            _merge(found, _claim(client, sid, record.attrs, record.resource))
    return found


def claims_from_spans(spans: Iterable[Span]) -> dict[tuple[str, str], SessionClaims]:
    found: dict[tuple[str, str], SessionClaims] = {}
    for span in spans:
        sid = as_id(span.attrs.get("session.id"))
        if span.service == _CLAUDE and sid:
            _merge(found, _claim("claude_code", sid, span.attrs, span.resource))
    return found


def resolve_owner(
    token_user: dict,
    claims: SessionClaims,
    *,
    user_by_email: Callable[[str], dict | None],
    assigned_user_id: str | None,
) -> Owner:
    if not is_service_account(token_user):
        return Owner(token_user["id"], "token", None)
    for source, email in (("management", claims.management_email), ("client", claims.client_email)):
        user = user_by_email(email) if email else None
        if user:
            return Owner(user["id"], source, None)
    if assigned_user_id:
        return Owner(assigned_user_id, "admin", None)
    return Owner(None, None, None)
```

If `as_id` is not exported by `events.py` under that name after Part 1, use the helper Part 1 added for id coercion (search `def as_` in `events.py`). The repository's owner rule (Part 1, `_resolve_owner`) must treat `Owner(None, None, None)` as "no owner", and the identity id is filled by the ingest service (Task 3), which constructs `Owner(user_id, source, identity_id)`.

Repository, `src/repositories/client_sessions_pg.py`:

```python
    def upsert_identity_in(self, conn: Connection, identity: Any, seen_at: datetime) -> tuple[str, str | None]:
        row = conn.execute(
            sa.text(
                "insert into client_identities (id, kind, value, first_seen_at, last_seen_at) "
                "values (:id, :kind, :value, :at, :at) "
                "on conflict (kind, value) do update set last_seen_at = greatest(client_identities.last_seen_at, excluded.last_seen_at) "
                "returning id, user_id"
            ),
            {"id": str(uuid.uuid4()), "kind": identity.kind, "value": identity.value, "at": _utc(seen_at)},
        ).one()
        return row.id, row.user_id
```

- [ ] **Step 4: Run them to see them pass**

Run: same as Step 2.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/ownership.py src/repositories/client_sessions_pg.py tests/test_session_telemetry_ownership.py tests/db_pg/test_client_sessions_pg.py
git commit -m "feat(session-telemetry): client identities and owner resolution"
```

---

### Task 3: The ingest service

**Files:**
- Create: `src/session_telemetry/ingest.py`
- Modify: `src/repositories/client_sessions_pg.py` (`insert_batch_in`)
- Test: `tests/db_pg/test_session_telemetry_ingest.py`

**Interfaces:**
- Consumes: Tasks 1-2; Part 1 `decode_logs`, `decode_traces`, both mappers, `ensure_month`, `ensure_day`, `append_in`, `SessionOwnerConflict`.
- Produces:
  - `SIGNALS = ("logs", "traces", "metrics")`
  - `@dataclass(frozen=True) class IngestResult: stored: int; sessions: int; changed_sessions: tuple[str, ...]; conflicts: int`
  - `ingest(signal: str, body: bytes, *, token_user: dict, token_id: str | None, received_at: datetime | None = None) -> IngestResult` — raises `UndecodableBatch` for a body that is not the signal's protobuf; returns an empty result for `metrics` and for batches without known services (nothing written, no raw batch).
  - Repository: `insert_batch_in(conn, *, received_at, signal, token_id, owner_user_id, body) -> None`.

Transaction (spec, "Writing a request"): `ensure_month` and `ensure_day` first (own transactions), then one transaction: `SET LOCAL synchronous_commit = off`, raw batch insert, per session: identity upsert, owner resolution, `append_in` inside a SAVEPOINT (`conn.begin_nested()`); a `SessionOwnerConflict` rolls back only that savepoint and increments `conflicts`.

- [ ] **Step 1: Write the failing tests**

`tests/db_pg/test_session_telemetry_ingest.py` (use the same engine/repository fixture style as `tests/db_pg/test_client_sessions_pg.py`, which runs the migrations; make `client_sessions_repo()` resolve to that engine the same way its registry test does):

```python
from datetime import UTC, datetime

import pytest

from src.session_telemetry.ingest import ingest
from src.session_telemetry.otlp import UndecodableBatch
from tests.session_telemetry_fixtures import batches

T0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}


def _all(name, user=PERSON):
    return [ingest(signal, body, token_user=user, token_id="tok-1", received_at=T0) for signal, body in batches(name)]


def test_a_captured_session_is_stored_with_its_raw_batches(repo, pg_engine_with_schema, sessions_repo_bound):
    results = _all("claude_rich")
    assert sum(r.stored for r in results) > 0
    with pg_engine_with_schema.connect() as conn:
        raw = conn.exec_driver_sql("select count(*) from telemetry_batches").scalar()
    assert raw == sum(1 for s, _ in batches("claude_rich") if s != "metrics")
    sid = next(iter({c for r in results for c in r.changed_sessions}))
    assert repo.get(sid)["owner_user_id"] == "u-anna"


def test_a_second_delivery_stores_nothing_new(repo, sessions_repo_bound):
    _all("codex_multi")
    again = _all("codex_multi")
    assert sum(r.stored for r in again) == 0 and not any(r.changed_sessions for r in again)


def test_metrics_are_discarded(repo, sessions_repo_bound):
    result = ingest("metrics", b"\x0a\x00", token_user=PERSON, token_id=None, received_at=T0)
    assert result.stored == 0 and result.sessions == 0


def test_garbage_is_refused(sessions_repo_bound):
    with pytest.raises(UndecodableBatch):
        ingest("logs", b"\xff\x00not protobuf", token_user=PERSON, token_id=None, received_at=T0)


def test_a_session_owned_by_another_person_is_skipped_not_fatal(repo, sessions_repo_bound):
    other = {"id": "u-jane", "email": "jane@example.com", "kind": "human"}
    first = batches("codex_basic")[:1]
    for signal, body in first:
        ingest(signal, body, token_user=other, token_id=None, received_at=T0)
    results = [ingest(s, b, token_user=PERSON, token_id=None, received_at=T0) for s, b in batches("codex_basic")]
    assert sum(r.conflicts for r in results) >= 1
    assert all(r is not None for r in results)
```

Define `sessions_repo_bound` in the test module as a fixture that binds `client_sessions_repo()` and `users_repo()` to the test database (reuse the mechanism the Part 1 registry test uses).

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_session_telemetry_ingest.py -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**

Repository:

```python
    def insert_batch_in(self, conn: Connection, *, received_at: datetime, signal: str, token_id: str | None, owner_user_id: str | None, body: bytes) -> None:
        at = _utc(received_at)
        conn.execute(
            sa.text(
                "insert into telemetry_batches (received_on, received_at, signal, token_id, owner_user_id, body) "
                "values (:day, :at, :signal, :token, :owner, :body)"
            ),
            {"day": at.date(), "at": at, "signal": signal, "token": token_id, "owner": owner_user_id, "body": body},
        )
```

`src/session_telemetry/ingest.py`:

```python
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from src.repositories import client_sessions_repo, users_repo
from src.repositories.client_sessions_pg import Owner, SessionOwnerConflict
from src.service_accounts import is_service_account
from src.session_telemetry import claude_code, codex
from src.session_telemetry.otlp import decode_logs, decode_traces
from src.session_telemetry.ownership import claims_from_logs, claims_from_spans, resolve_owner

SIGNALS = ("logs", "traces", "metrics")


@dataclass(frozen=True)
class IngestResult:
    stored: int
    sessions: int
    changed_sessions: tuple[str, ...]
    conflicts: int


_EMPTY = IngestResult(0, 0, (), 0)


def _decode(signal: str, body: bytes):
    if signal == "logs":
        records = decode_logs(body)
        return claude_code.events_from_logs(records) + codex.events_from_logs(records), claims_from_logs(records)
    spans = decode_traces(body)
    return claude_code.events_from_spans(spans), claims_from_spans(spans)


def ingest(signal: str, body: bytes, *, token_user: dict, token_id: str | None, received_at: datetime | None = None) -> IngestResult:
    if signal not in SIGNALS:
        raise ValueError(f"unknown signal {signal!r}")
    if signal == "metrics":
        return _EMPTY
    events, claims = _decode(signal, body)
    if not events:
        return _EMPTY
    repo = client_sessions_repo()
    users = users_repo()
    at = (received_at or datetime.now(UTC)).astimezone(UTC)
    repo.ensure_month(at)
    repo.ensure_day(at)
    by_session = defaultdict(list)
    for event in events:
        by_session[(event.client, event.client_session_id)].append(event)
    stored = conflicts = 0
    changed: list[str] = []
    with repo.engine.begin() as conn:
        conn.exec_driver_sql("set local synchronous_commit = off")
        repo.insert_batch_in(
            conn, received_at=at, signal=signal, token_id=token_id,
            owner_user_id=None if is_service_account(token_user) else token_user["id"], body=body,
        )
        for key, group in sorted(by_session.items()):
            claim = claims.get(key)
            identity_id, assigned = (None, None)
            if claim and claim.identity and is_service_account(token_user):
                identity_id, assigned = repo.upsert_identity_in(conn, claim.identity, at)
            owner = resolve_owner(token_user, claim, user_by_email=users.get_by_email_ci, assigned_user_id=assigned) if claim else resolve_owner(token_user, _no_claim(key), user_by_email=users.get_by_email_ci, assigned_user_id=None)
            owner = Owner(owner.user_id, owner.source, identity_id) if owner.user_id or identity_id else None
            savepoint = conn.begin_nested()
            try:
                [result] = repo.append_in(conn, group, source="telemetry", owner=owner, received_at=at)
            except SessionOwnerConflict:
                savepoint.rollback()
                conflicts += 1
                continue
            savepoint.commit()
            stored += result.inserted + result.replaced
            if result.changed:
                changed.append(result.session_id)
    return IngestResult(stored, len(by_session), tuple(changed), conflicts)
```

Write `_no_claim(key)` as a function returning `SessionClaims(key[0], key[1], None, None, None)` (import `SessionClaims`), and collapse the two `resolve_owner` calls into one using `claim or _no_claim(key)`. Expose the engine on the repository as a read-only property `engine` if Part 1 did not (`return self._engine`). The raw batch stores `owner_user_id` for a person token only; a shared batch can carry several users and is removed by the 7-day drop.

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/db_pg/test_session_telemetry_ingest.py tests/db_pg/test_client_sessions_pg.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/ingest.py src/repositories/client_sessions_pg.py tests/db_pg/test_session_telemetry_ingest.py
git commit -m "feat(session-telemetry): ingest service writes raw batch, identities and events in one transaction"
```

---

### Task 4: The OTLP routes

**Files:**
- Create: `app/api/otlp.py`
- Modify: `app/main.py` (import and `app.include_router(otlp_router)` in the API routers block)
- Modify: `src/audit_posture.py` (`POSTURE`)
- Modify: `tests/test_route_auth_guard.py` (`recognized_calls`)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`)
- Modify: `docs/api-reference.md`
- Modify: `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/test_otlp_route.py`

**Interfaces:**
- Consumes: `ingest`, `IngestResult`, `SIGNALS` (Task 3); `resolve_token_to_user(..., allow_telemetry_scope=True)` (Task 1); `empty_export_response(signal)` from `src/observability/otlp_scrub.py`.
- Produces: `POST /api/otlp/v1/{signal}`; dependency `require_otlp_principal(request) -> dict` (returns the token user, with `_token_id`).

- [ ] **Step 1: Write the failing tests**

`tests/test_otlp_route.py` (Postgres-backed app fixture as other `tests/db_pg` API tests use; place the file under `tests/db_pg/` if that is where such fixtures live):

```python
import asyncio
import gzip

from tests.session_telemetry_fixtures import batches


def _post(client, signal, body, token, **headers):
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/x-protobuf", **headers}
    return client.post(f"/api/otlp/v1/{signal}", content=body, headers=h)


def test_a_logs_batch_is_accepted(otlp_client, telemetry_token):
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    r = _post(otlp_client, signal, body, telemetry_token)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-protobuf")


def test_gzip_is_accepted(otlp_client, telemetry_token):
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    assert _post(otlp_client, signal, gzip.compress(body), telemetry_token, **{"Content-Encoding": "gzip"}).status_code == 200


def test_status_codes(otlp_client, telemetry_token):
    assert otlp_client.post("/api/otlp/v1/logs", content=b"", headers={"Content-Type": "application/x-protobuf"}).status_code == 401
    assert _post(otlp_client, "logs", b"\xff\x00junk", telemetry_token).status_code == 400
    assert _post(otlp_client, "logs", b"x", telemetry_token, **{"Content-Type": "application/json"}).status_code == 415
    assert _post(otlp_client, "logs", b"\x00" * (8 * 1024 * 1024 + 1), telemetry_token).status_code == 413
    bomb = gzip.compress(b"\x00" * (9 * 1024 * 1024))
    assert _post(otlp_client, "logs", bomb, telemetry_token, **{"Content-Encoding": "gzip"}).status_code == 413
    assert _post(otlp_client, "nope", b"", telemetry_token).status_code == 404
    assert _post(otlp_client, "metrics", b"\x0a\x00", telemetry_token).status_code == 200


def test_a_general_token_is_also_accepted(otlp_client, general_token):
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    assert _post(otlp_client, signal, body, general_token).status_code == 200


def test_requests_beyond_the_slots_get_503(monkeypatch, otlp_client, telemetry_token):
    import app.api.otlp as otlp

    monkeypatch.setattr(otlp, "_SLOT_WAIT_SECONDS", 0.05)
    otlp._slots = asyncio.Semaphore(0)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
```

Provide fixtures `otlp_client`, `telemetry_token`, `general_token` in the test module from the repo's Postgres app fixture (`seeded_app_both` restricted to `pg`, or the PG-only fixture other PG API tests use), minting tokens with `mint_pat`. Reset `otlp._slots` after the slot test.

Also add to `tests/db_pg/test_endpoints_smoke.py` a class covering the route on both backends:

```python
class TestOtlpIngestSmoke:
    COVERED_ROUTES = {"POST /api/otlp/v1/{signal}"}

    def test_ingest_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.post("/api/otlp/v1/metrics", content=b"\x0a\x00", headers={**h, "Content-Type": "application/x-protobuf"})
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
        else:
            assert r.status_code == 200
```

Use the fixture's real key for the backend name (check `tests/db_pg/conftest.py::seeded_app_both`).

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_otlp_route.py -q`
Expected: FAIL (404 on every request).

- [ ] **Step 3: Implement**

`app/api/otlp.py`:

```python
from __future__ import annotations

import asyncio
import zlib

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from app.auth.pat_resolver import resolve_token_to_user
from src.observability.otlp_scrub import empty_export_response
from src.repositories import client_sessions_repo
from src.session_telemetry.ingest import SIGNALS, ingest
from src.session_telemetry.otlp import UndecodableBatch

router = APIRouter(prefix="/api/otlp/v1", tags=["otlp"])

_MAX_BODY_BYTES = 8 * 1024 * 1024
_MAX_CONCURRENT = 8
_SLOT_WAIT_SECONDS = 5.0
_RETRY_AFTER = "5"
_PROTOBUF = "application/x-protobuf"
_slots = asyncio.Semaphore(_MAX_CONCURRENT)


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail={"code": "otlp_busy"}, headers={"Retry-After": _RETRY_AFTER})


async def require_otlp_principal(request: Request) -> dict:
    auth = request.headers.get("authorization") or ""
    token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    user, _reason = await run_in_threadpool(resolve_token_to_user, None, token, request, allow_telemetry_scope=True)
    if user is None:
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    return user


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
        chunks.append(chunk)
    body = b"".join(chunks)
    if (request.headers.get("content-encoding") or "").strip().lower() != "gzip":
        return body
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = inflater.decompress(body, _MAX_BODY_BYTES + 1)
    except zlib.error as exc:
        raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc
    if len(out) > _MAX_BODY_BYTES or inflater.unconsumed_tail:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    return out


@router.post("/{signal}")
async def receive(signal: str, request: Request, user: dict = Depends(require_otlp_principal)) -> Response:
    """Receive one OTLP/HTTP protobuf export request (logs, traces or metrics) from Claude Code or Codex."""
    if signal not in SIGNALS:
        raise HTTPException(status_code=404, detail={"code": "otlp_unknown_signal"})
    if not (request.headers.get("content-type") or "").startswith(_PROTOBUF):
        raise HTTPException(status_code=415, detail={"code": "otlp_protobuf_only"})
    client_sessions_repo()
    try:
        await asyncio.wait_for(_slots.acquire(), timeout=_SLOT_WAIT_SECONDS)
    except TimeoutError as exc:
        raise _busy() from exc
    try:
        body = await _read_body(request)
        try:
            await run_in_threadpool(ingest, signal, body, token_user=user, token_id=user.get("_token_id"))
        except UndecodableBatch as exc:
            raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc
        except OSError as exc:
            raise _busy() from exc
    finally:
        _slots.release()
    return Response(content=empty_export_response(signal), media_type=_PROTOBUF)
```

The bare `client_sessions_repo()` call makes a DuckDB instance answer the typed `501` before any work. Database unavailability surfaces as `sqlalchemy.exc.OperationalError`; catch it next to `OSError` and answer `_busy()`. If `resolve_token_to_user` does not put the token id on the user dict, read `jti` from the token's payload instead (look at what the resolver returns for a PAT) and pass it as `token_id`; storing `None` is acceptable when no id is available.

Wiring (each exact):
- `app/main.py`: `from app.api.otlp import router as otlp_router` beside the other API router imports; `app.include_router(otlp_router)` in the API routers block before the web catch-all.
- `src/audit_posture.py` `POSTURE`: `"POST /api/otlp/v1/{signal}": "exempt:noise",`.
- `tests/test_route_auth_guard.py`: import `require_otlp_principal` from `app.api.otlp` and add it to `recognized_calls`, with the docstring sentence: "`app/api/otlp.py`'s `require_otlp_principal` resolves the same token store, admitting the telemetry scope."
- `tests/test_documentation_api_triple_surface.py` `_EXEMPT`: `"/api/otlp/v1/{signal}": "machine ingest endpoint for OpenTelemetry exporters; no CLI or MCP surface",`.
- `docs/api-reference.md`: a section `### \`/api/otlp/v1\` — Session telemetry ingest` with the row `- /api/otlp/v1/{signal} — \`POST\`: OTLP/HTTP protobuf export from Claude Code and Codex (\`logs\`, \`traces\`; \`metrics\` accepted and discarded). Any valid token; a \`telemetry\`-scoped token works only here. 8 MB after decompression, 8 concurrent requests per process, \`503\` + \`Retry-After\` when busy. Postgres only (\`501\` on DuckDB).`

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_otlp_route.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py -q`
Expected: PASS. Also run `.venv/bin/pytest tests/db_pg/test_endpoints_smoke.py -k "OtlpIngest or every_route" -q`.

- [ ] **Step 5: Commit**

```bash
git add app/api/otlp.py app/main.py src/audit_posture.py tests/test_route_auth_guard.py tests/test_documentation_api_triple_surface.py docs/api-reference.md tests/db_pg/test_endpoints_smoke.py tests/test_otlp_route.py
git commit -m "feat(session-telemetry): POST /api/otlp/v1/{signal}"
```

---

### Task 5: Admin operations — REST

**Files:**
- Create: `app/api/admin_telemetry_ingest.py`
- Modify: `src/repositories/client_sessions_pg.py` (`ingest_status`, `list_identities`, `assign_identity`, `unassign_identity`)
- Modify: `app/main.py`, `src/audit_events.py`, `src/audit_posture.py`, `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/db_pg/test_admin_telemetry_ingest.py`

**Interfaces:**
- Produces routes:
  - `GET /api/admin/telemetry/ingest` → `{"last_received_at", "sessions": {"total", "last_24h"}, "batches_last_24h", "unassigned_sessions", "claimed_sessions", "identities": {"total", "unassigned"}, "duplicate_summaries": 0}` (`duplicate_summaries` stays `0` until Part 3 writes summaries).
  - `GET /api/admin/telemetry/identities?unassigned=<bool>&limit=<1-500>` → `{"identities": [{"id", "kind", "value", "user_id", "user_email", "assigned_by", "assigned_at", "first_seen_at", "last_seen_at", "sessions"}]}`
  - `PUT /api/admin/telemetry/identities/{identity_id}` body `{"user": "<e-mail or user id>"}` → the identity row plus `"reowned_sessions": n`
  - `DELETE /api/admin/telemetry/identities/{identity_id}` → `204`
- Repository:
  - `ingest_status() -> dict`
  - `list_identities(*, unassigned_only: bool, limit: int) -> list[dict]`
  - `assign_identity(identity_id: str, user_id: str, by_user_id: str) -> int | None` (None when the identity does not exist; returns sessions re-owned)
  - `unassign_identity(identity_id: str) -> bool`

Assignment rule (spec): an assignment applies to that identity's existing sessions and every later one until removed; it re-owns sessions whose `owner_source` is null or `admin` (never `token`, `upload`, `management` or `client`). Removing it clears `user_id` on the identity and resets `admin`-owned sessions of that identity to unassigned.

- [ ] **Step 1: Write the failing tests**

```python
import pytest


def test_status_lists_counts(admin_client, stored_unassigned_session):
    r = admin_client.get("/api/admin/telemetry/ingest")
    assert r.status_code == 200
    body = r.json()
    assert body["unassigned_sessions"] == 1 and body["identities"]["unassigned"] == 1


def test_assigning_an_identity_reowns_its_unassigned_sessions(admin_client, stored_unassigned_session, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities", params={"unassigned": True}).json()["identities"][0]
    r = admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["email"]})
    assert r.status_code == 200 and r.json()["reowned_sessions"] == 1
    assert admin_client.get("/api/admin/telemetry/ingest").json()["unassigned_sessions"] == 0


def test_unassigning_resets_admin_owned_sessions(admin_client, stored_unassigned_session, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["id"]})
    assert admin_client.delete(f"/api/admin/telemetry/identities/{identity['id']}").status_code == 204
    assert admin_client.get("/api/admin/telemetry/ingest").json()["unassigned_sessions"] == 1


def test_a_verified_session_is_never_reowned(admin_client, stored_person_session_with_identity, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    r = admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["id"]})
    assert r.json()["reowned_sessions"] == 0


@pytest.mark.parametrize("method,path", [("get", "/api/admin/telemetry/ingest"), ("get", "/api/admin/telemetry/identities")])
def test_non_admins_get_403(analyst_client, method, path):
    assert getattr(analyst_client, method)(path).status_code == 403


def test_unknown_identity_and_unknown_user_are_404(admin_client, stored_unassigned_session):
    assert admin_client.put("/api/admin/telemetry/identities/nope", json={"user": "a@example.com"}).status_code == 404
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    assert admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": "nobody@example.com"}).status_code == 404
```

Fixtures: `stored_unassigned_session` ingests `codex_basic` with a service-account user (no matching e-mail) through `ingest(...)`; `stored_person_session_with_identity` ingests a session with a person token and then upserts an identity for it by setting `identity_id` on the session row in the fixture; `admin_client` / `analyst_client` from the repo's seeded PG app fixture.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_admin_telemetry_ingest.py -q`
Expected: FAIL (404).

- [ ] **Step 3: Implement**

Repository methods (SQL in the repository, no data in identifiers):

```python
    def ingest_status(self) -> dict:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "select max(last_received_at) as last_received_at, count(*) as total, "
                    "count(*) filter (where last_received_at > now() - interval '24 hours') as last_24h, "
                    "count(*) filter (where owner_user_id is null) as unassigned, "
                    "count(*) filter (where owner_source in ('management', 'client')) as claimed from client_sessions"
                )
            ).mappings().one()
            batches = conn.execute(sa.text("select count(*) from telemetry_batches where received_at > now() - interval '24 hours'")).scalar_one()
            identities = conn.execute(
                sa.text("select count(*) as total, count(*) filter (where user_id is null) as unassigned from client_identities")
            ).mappings().one()
        return {
            "last_received_at": row["last_received_at"],
            "sessions": {"total": row["total"], "last_24h": row["last_24h"]},
            "batches_last_24h": batches,
            "unassigned_sessions": row["unassigned"],
            "claimed_sessions": row["claimed"],
            "identities": {"total": identities["total"], "unassigned": identities["unassigned"]},
            "duplicate_summaries": 0,
        }

    def list_identities(self, *, unassigned_only: bool, limit: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select i.*, (select count(*) from client_sessions s where s.identity_id = i.id) as sessions "
                    "from client_identities i where (:all or i.user_id is null) order by i.last_seen_at desc limit :limit"
                ),
                {"all": not unassigned_only, "limit": limit},
            ).mappings().all()
        return [dict(r) for r in rows]

    def assign_identity(self, identity_id: str, user_id: str, by_user_id: str) -> int | None:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text("update client_identities set user_id = :u, assigned_by = :by, assigned_at = now() where id = :id returning id"),
                {"u": user_id, "by": by_user_id, "id": identity_id},
            ).first()
            if found is None:
                return None
            return conn.execute(
                sa.text(
                    "update client_sessions set owner_user_id = :u, owner_source = 'admin', revision = revision + 1 "
                    "where identity_id = :id and (owner_source is null or owner_source = 'admin') and owner_user_id is distinct from :u"
                ),
                {"u": user_id, "id": identity_id},
            ).rowcount

    def unassign_identity(self, identity_id: str) -> bool:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text("update client_identities set user_id = null, assigned_by = null, assigned_at = null where id = :id returning id"),
                {"id": identity_id},
            ).first()
            if found is None:
                return False
            conn.execute(
                sa.text(
                    "update client_sessions set owner_user_id = null, owner_source = null, revision = revision + 1 "
                    "where identity_id = :id and owner_source = 'admin'"
                ),
                {"id": identity_id},
            )
            return True
```

Routes, `app/api/admin_telemetry_ingest.py`:

```python
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.repositories import client_sessions_repo, users_repo

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry-ingest"])


class AssignIdentityRequest(BaseModel):
    user: str


@router.get("/ingest")
def ingest_status(admin: dict = Depends(require_admin)) -> dict:
    """Session telemetry ingest: last batch, session and batch counts, unassigned and claimed sessions, identities."""
    status = client_sessions_repo().ingest_status()
    log_safe(user_id=admin["id"], action="telemetry.ingest_status.read", resource="telemetry:ingest", params={})
    return status


@router.get("/identities")
def list_identities(
    unassigned: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    admin: dict = Depends(require_admin),
) -> dict:
    """Client identities seen through shared tokens, with the account each is assigned to."""
    rows = client_sessions_repo().list_identities(unassigned_only=unassigned, limit=limit)
    emails = users_repo().get_by_ids([r["user_id"] for r in rows if r["user_id"]])
    for r in rows:
        r["user_email"] = emails.get(r["user_id"]) if r["user_id"] else None
    log_safe(user_id=admin["id"], action="telemetry.identities.read", resource="telemetry:identities", params={"unassigned": unassigned})
    return {"identities": rows}


def _user_id(ref: str) -> str:
    users = users_repo()
    user = users.get_by_id(ref) or users.get_by_email_ci(ref)
    if not user:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    return user["id"]


@router.put("/identities/{identity_id}")
def assign_identity(identity_id: str, payload: AssignIdentityRequest, admin: dict = Depends(require_admin)) -> dict:
    """Assign a client identity to an account; its unassigned and admin-assigned sessions move to that account."""
    user_id = _user_id(payload.user)
    reowned = client_sessions_repo().assign_identity(identity_id, user_id, admin["id"])
    if reowned is None:
        raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
    log_safe(user_id=admin["id"], action="telemetry.identity.assign", resource=f"telemetry_identity:{identity_id}", params={"user_id": user_id, "reowned_sessions": reowned})
    return {"id": identity_id, "user_id": user_id, "reowned_sessions": reowned}


@router.delete("/identities/{identity_id}", status_code=204)
def unassign_identity(identity_id: str, admin: dict = Depends(require_admin)) -> Response:
    """Remove a client identity's assignment; its admin-assigned sessions become unassigned."""
    if not client_sessions_repo().unassign_identity(identity_id):
        raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
    log_safe(user_id=admin["id"], action="telemetry.identity.unassign", resource=f"telemetry_identity:{identity_id}", params={})
    return Response(status_code=204)
```

`users_repo().get_by_ids` returns `{id: email}` (Part 0 fact sheet); if it returns a different shape, adapt the mapping. Handlers are sync `def` so FastAPI runs them in the threadpool.

Wiring:
- `app/main.py`: import and `app.include_router(admin_telemetry_ingest_router)`. Check no existing route under `/api/admin/telemetry` already uses `/ingest` or `/identities` (`grep -rn '"/ingest"\|"/identities"' app/api`).
- `src/audit_events.py` `CATALOG` (append at the end, append-only):

```python
    "telemetry.ingest_status.read": AuditEvent("telemetry.ingest_status.read", "read", "An admin read the session telemetry ingest status."),
    "telemetry.identities.read": AuditEvent("telemetry.identities.read", "read", "An admin listed client identities seen by session telemetry."),
    "telemetry.identity.assign": AuditEvent("telemetry.identity.assign", "mutation", "An admin assigned a client identity to an account."),
    "telemetry.identity.unassign": AuditEvent("telemetry.identity.unassign", "mutation", "An admin removed a client identity's assignment."),
```

- `src/audit_posture.py`: `POSTURE["PUT /api/admin/telemetry/identities/{identity_id}"] = "telemetry.identity.assign"`, `POSTURE["DELETE /api/admin/telemetry/identities/{identity_id}"] = "telemetry.identity.unassign"`, `READ_POSTURE["GET /api/admin/telemetry/ingest"] = "telemetry.ingest_status.read"`, `READ_POSTURE["GET /api/admin/telemetry/identities"] = "telemetry.identities.read"`, and add both GET routes to `READ_SELF_AUDITING` (the handlers write their own rows).
- `docs/api-reference.md`: rows for the four paths in the same section as Task 4 (or an admin subsection), each naming its CLI command and MCP tool (Tasks 6-7).
- `tests/db_pg/test_endpoints_smoke.py`: a `TestTelemetryIngestAdminSmoke` class with `COVERED_ROUTES` = the four method-qualified paths; on DuckDB each answers `501`, on Postgres `GET`s answer `200` and `PUT`/`DELETE` of an unknown id answer `404`.
- Parity sweeps: the two parameter-free GETs are PG-only, so add both to `_PG_ONLY_ROUTE_EXEMPTIONS` in `tests/db_pg/test_get_status_parity_sweep.py` with the reason "reads client_sessions / client_identities, PG-only tables (0197_client_sessions, A3 ratchet)".

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/db_pg/test_admin_telemetry_ingest.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_api_docs_coverage.py -q` and `.venv/bin/pytest tests/db_pg/test_endpoints_smoke.py -k "TelemetryIngest or every_route" tests/db_pg/test_get_status_parity_sweep.py -q`
Expected: PASS. `test_documentation_api_triple_surface.py` stays red until Tasks 6-7.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_telemetry_ingest.py src/repositories/client_sessions_pg.py app/main.py src/audit_events.py src/audit_posture.py docs/api-reference.md tests/db_pg/test_endpoints_smoke.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_admin_telemetry_ingest.py
git commit -m "feat(session-telemetry): admin ingest status and client identity assignment"
```

---

### Task 6: Admin operations — CLI

**Files:**
- Modify: `cli/commands/admin_usage.py` (the `agnes admin telemetry` group)
- Test: `tests/test_cli_admin_telemetry_ingest.py`

**Interfaces:**
- Produces: `agnes admin telemetry ingest-status [--json]`, `agnes admin telemetry identities [--unassigned] [--limit N] [--json]`, `agnes admin telemetry assign IDENTITY_ID USER`, `agnes admin telemetry unassign IDENTITY_ID`.

- [ ] **Step 1: Write the failing tests**

```python
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


def test_ingest_status_json(monkeypatch):
    import cli.commands.admin_usage as mod

    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(200, {"unassigned_sessions": 2}) if path == "/api/admin/telemetry/ingest" else _Resp(404))
    r = runner.invoke(app, ["admin", "telemetry", "ingest-status", "--json"])
    assert r.exit_code == 0 and '"unassigned_sessions": 2' in r.output


def test_identities_passes_filters(monkeypatch):
    import cli.commands.admin_usage as mod

    seen = {}

    def fake(path, **kw):
        seen.update(path=path, params=kw.get("params"))
        return _Resp(200, {"identities": []})

    monkeypatch.setattr(mod, "api_get", fake)
    r = runner.invoke(app, ["admin", "telemetry", "identities", "--unassigned", "--limit", "5", "--json"])
    assert r.exit_code == 0 and seen == {"path": "/api/admin/telemetry/identities", "params": {"unassigned": True, "limit": 5}}


def test_assign_and_unassign(monkeypatch):
    import cli.commands.admin_usage as mod

    calls = []
    monkeypatch.setattr(mod, "api_put", lambda path, **kw: calls.append(("put", path, kw.get("json"))) or _Resp(200, {"reowned_sessions": 3}))
    monkeypatch.setattr(mod, "api_delete", lambda path, **kw: calls.append(("delete", path, None)) or _Resp(204))
    assert runner.invoke(app, ["admin", "telemetry", "assign", "id-1", "anna@example.com"]).exit_code == 0
    assert runner.invoke(app, ["admin", "telemetry", "unassign", "id-1"]).exit_code == 0
    assert calls == [("put", "/api/admin/telemetry/identities/id-1", {"user": "anna@example.com"}), ("delete", "/api/admin/telemetry/identities/id-1", None)]
```

If `admin_usage.py` imports the helpers under other names (`from cli.client import api_get, ...`), patch those names.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_cli_admin_telemetry_ingest.py -q`
Expected: FAIL (`No such command`).

- [ ] **Step 3: Implement**

In `cli/commands/admin_usage.py`, beside the `otlp-*` commands, on the same typer group object they use:

```python
@telemetry_app.command("ingest-status")
def ingest_status(as_json: bool = typer.Option(False, "--json")):
    """Show session telemetry ingest: last batch, counts, unassigned and claimed sessions, identities."""
    resp = api_get("/api/admin/telemetry/ingest")
    _handle_error(resp, "telemetry ingest-status")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"last batch: {data.get('last_received_at') or 'never'}")
    typer.echo(f"sessions: {data['sessions']['total']} ({data['sessions']['last_24h']} in 24 h), unassigned {data['unassigned_sessions']}, claimed {data['claimed_sessions']}")
    typer.echo(f"identities: {data['identities']['total']} ({data['identities']['unassigned']} unassigned)")


@telemetry_app.command("identities")
def identities(
    unassigned: bool = typer.Option(False, "--unassigned"),
    limit: int = typer.Option(100, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List client identities seen through shared tokens."""
    resp = api_get("/api/admin/telemetry/identities", params={"unassigned": unassigned, "limit": limit})
    _handle_error(resp, "telemetry identities")
    rows = resp.json()["identities"]
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    for r in rows:
        typer.echo(f"{r['id']}  {r['kind']:8s} {r['value']}  -> {r.get('user_email') or 'unassigned'}  ({r['sessions']} sessions)")


@telemetry_app.command("assign")
def assign(identity_id: str = typer.Argument(...), user: str = typer.Argument(..., help="Account e-mail or user id")):
    """Assign a client identity to an account."""
    resp = api_put(f"/api/admin/telemetry/identities/{identity_id}", json={"user": user})
    _handle_error(resp, "telemetry assign")
    typer.echo(f"assigned; {resp.json()['reowned_sessions']} sessions moved")


@telemetry_app.command("unassign")
def unassign(identity_id: str = typer.Argument(...)):
    """Remove a client identity's assignment."""
    resp = api_delete(f"/api/admin/telemetry/identities/{identity_id}")
    _handle_error(resp, "telemetry unassign")
    typer.echo("unassigned")
```

Use the group variable, JSON module alias and `_handle_error` import that `admin_usage.py` already uses; add `api_put`/`api_delete` imports if missing. Path segments: encode `identity_id` with `urllib.parse.quote(identity_id, safe="")`.

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_cli_admin_telemetry_ingest.py tests/test_cli_api_parity.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/admin_usage.py tests/test_cli_admin_telemetry_ingest.py
git commit -m "feat(cli): agnes admin telemetry ingest-status, identities, assign, unassign"
```

---

### Task 7: Admin operations — MCP tools and the triple-surface map

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (`FOUNDATION_TOOL_NAMES`, four tools)
- Modify: `src/audit_posture.py` (`MCP_TOOL_POSTURE`)
- Modify: `tests/test_mcp_http.py` (exact tool set), `tests/test_documentation_api_triple_surface.py` (`_COHORT`)

**Interfaces:**
- Produces: `admin_telemetry_ingest_status()`, `admin_telemetry_identities(unassigned: bool = False, limit: int = 100)`, `admin_telemetry_identity_assign(identity_id: str, user: str)`, `admin_telemetry_identity_unassign(identity_id: str)`.

- [ ] **Step 1: Write the failing test change**

Add the four names to the literal set in `tests/test_mcp_http.py::TestToolRegistration::test_exact_server_side_tool_set`, and to `_COHORT` in `tests/test_documentation_api_triple_surface.py`:

```python
    "/api/admin/telemetry/ingest": ("admin telemetry ingest-status", "admin_telemetry_ingest_status"),
    "/api/admin/telemetry/identities": ("admin telemetry identities", "admin_telemetry_identities"),
    "/api/admin/telemetry/identities/{identity_id}": ("admin telemetry assign", "admin_telemetry_identity_assign"),
```

(`_COHORT` is keyed by path; the PUT and DELETE share one path, so the DELETE's surfaces are the `unassign` command and `admin_telemetry_identity_unassign`, documented in the API reference row.)

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_mcp_http.py -k exact_server_side tests/test_documentation_api_triple_surface.py -q`
Expected: FAIL (tools missing).

- [ ] **Step 3: Implement**

Add the names to `FOUNDATION_TOOL_NAMES` next to the other `admin_*` entries, then inside `register_foundation_tools`:

```python
    @tool(read_only=True, title="Read session telemetry ingest status")
    async def admin_telemetry_ingest_status() -> dict:
        """Session telemetry ingest status (admin only): last batch, session and batch counts, unassigned and claimed sessions, identities.

        Mirrors ``GET /api/admin/telemetry/ingest`` and ``agnes admin telemetry ingest-status``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{base_url}/api/admin/telemetry/ingest", headers=headers_fn(), timeout=30)
            _raise_for_status_with_detail(r)
            return r.json()

    @tool(read_only=True, title="List client identities")
    async def admin_telemetry_identities(unassigned: bool = False, limit: int = 100) -> dict:
        """Client identities seen through shared telemetry tokens and the account each is assigned to (admin only).

        Mirrors ``GET /api/admin/telemetry/identities`` and ``agnes admin telemetry identities``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.get(
                f"{base_url}/api/admin/telemetry/identities",
                headers=headers_fn(),
                params={"unassigned": unassigned, "limit": limit},
                timeout=30,
            )
            _raise_for_status_with_detail(r)
            return r.json()

    @tool(read_only=False, idempotent=True, title="Assign a client identity to an account")
    async def admin_telemetry_identity_assign(identity_id: str, user: str) -> dict:
        """Assign a client identity to an account by e-mail or user id; its unassigned sessions move to it (admin only).

        Mirrors ``PUT /api/admin/telemetry/identities/{identity_id}`` and ``agnes admin telemetry assign``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.put(
                f"{base_url}/api/admin/telemetry/identities/{_path_segment(identity_id)}",
                headers=headers_fn(),
                json={"user": user},
                timeout=30,
            )
            _raise_for_status_with_detail(r)
            return r.json()

    @tool(read_only=False, destructive=True, idempotent=True, title="Remove a client identity's assignment")
    async def admin_telemetry_identity_unassign(identity_id: str) -> dict:
        """Remove a client identity's assignment; its admin-assigned sessions become unassigned (admin only).

        Mirrors ``DELETE /api/admin/telemetry/identities/{identity_id}`` and ``agnes admin telemetry unassign``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.delete(
                f"{base_url}/api/admin/telemetry/identities/{_path_segment(identity_id)}",
                headers=headers_fn(),
                timeout=30,
            )
            _raise_for_status_with_detail(r)
            return {"unassigned": True}
```

Check `tests/test_mcp_tool_parity.py::_TITLE_VERBS` accepts the title verbs used ("Read", "List", "Assign", "Remove"); pick a listed verb if one is not. `MCP_TOOL_POSTURE` in `src/audit_posture.py`: `admin_telemetry_ingest_status` → `"telemetry.ingest_status.read"`, `admin_telemetry_identities` → `"telemetry.identities.read"`, `admin_telemetry_identity_assign` → `"telemetry.identity.assign"`, `admin_telemetry_identity_unassign` → `"telemetry.identity.unassign"`.

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_mcp_tool_parity.py tests/test_mcp_http.py tests/test_documentation_api_triple_surface.py tests/test_audit_nonhttp_posture.py tests/test_admin_mcp_tool_count.py tests/test_mcp_reserved_tool_names.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/mcp/foundation_tools.py src/audit_posture.py tests/test_mcp_http.py tests/test_documentation_api_triple_surface.py
git commit -m "feat(mcp): admin telemetry ingest status and identity tools"
```

---

### Task 8: Purge, retention and the 7-day raw batches

**Files:**
- Modify: `src/repositories/client_sessions_pg.py` (`purge_owner`, `prune_sessions`, `drop_batches_before`)
- Modify: `src/session_purge.py` (`PurgeReport.client_sessions`, `purge_user`)
- Modify: `src/audit_retention.py` (`_TRAIL_PRUNERS`), `app/api/admin.py` (`run_retention_prune` windows)
- Test: `tests/db_pg/test_client_sessions_pg.py`, `tests/db_pg/test_session_purge_pg.py`, `tests/test_retention_prune.py`

**Interfaces:**
- Produces:
  - `purge_owner(user_id: str) -> int` — deletes the owner's sessions (events by session id within each session's partition) and the person-owned raw batches; returns sessions deleted.
  - `prune_sessions(retention_days: int, *, now: datetime | None = None) -> int` — sessions with `last_received_at` older than the window: whole month partitions dropped when every session in them expired; in a month held back past 31 days of the window, expired sessions deleted by row; returns sessions removed.
  - `drop_batches_before(day: date) -> int` — drops `telemetry_batches` day partitions older than `day`; returns partitions dropped.
  - Retention trails `client_sessions` (window = `retention.session_transcripts_days`) and `telemetry_batches` (fixed 7 days).

Partition drops never touch the partition of the current month or one that a session still writes to: `prune_sessions` only drops a month when no session in it has `last_received_at` within the window (Part 1 ruling: the write path does not recreate a dropped partition).

- [ ] **Step 1: Write the failing tests**

```python
def test_purge_owner_removes_sessions_events_and_batches(repo, pg_engine_with_schema):
    repo.append(_turn("p1"), source="telemetry", owner=Owner("u-gone", "token"), received_at=T0)
    repo.append(_turn("p2"), source="telemetry", owner=Owner("u-stays", "token"), received_at=T0)
    with pg_engine_with_schema.begin() as conn:
        repo.ensure_day(T0)
        repo.insert_batch_in(conn, received_at=T0, signal="logs", token_id=None, owner_user_id="u-gone", body=b"x")
    assert repo.purge_owner("u-gone") == 1
    assert repo.find("claude_code", "p1") is None and repo.find("claude_code", "p2") is not None
    with pg_engine_with_schema.connect() as conn:
        assert conn.exec_driver_sql("select count(*) from telemetry_batches where owner_user_id = 'u-gone'").scalar() == 0


def test_prune_drops_a_fully_expired_month_and_keeps_a_live_one(repo, pg_engine_with_schema):
    old = datetime(2026, 6, 10, tzinfo=UTC)
    repo.append(_turn("old"), source="telemetry", received_at=old)
    repo.append(_turn("new"), source="telemetry", received_at=T0)
    removed = repo.prune_sessions(30, now=T0)
    assert removed == 1 and repo.find("claude_code", "old") is None and repo.find("claude_code", "new") is not None
    with pg_engine_with_schema.connect() as conn:
        assert conn.exec_driver_sql("select to_regclass('client_session_events_2026_06')").scalar() is None


def test_a_month_held_back_by_a_live_session_deletes_only_its_expired_sessions(repo):
    old = datetime(2026, 6, 10, tzinfo=UTC)
    repo.append(_turn("dead"), source="telemetry", received_at=old)
    repo.append(_turn("alive")[:1], source="telemetry", received_at=old)
    repo.append(_turn("alive")[1:], source="telemetry", received_at=T0)
    removed = repo.prune_sessions(30, now=T0)
    assert removed == 1 and repo.find("claude_code", "alive") is not None


def test_old_raw_batch_partitions_are_dropped(repo, pg_engine_with_schema):
    for day in (T0 - timedelta(days=10), T0):
        repo.ensure_day(day)
    assert repo.drop_batches_before((T0 - timedelta(days=7)).date()) == 1
```

The "held back" rule deletes expired sessions by row only once the month is 31 days past the window; set `now` so the June month qualifies (window 30 days + 31 → anything older than ~61 days before `T0`), and assert both the "too early, keep" and the "late enough, delete" cases. In `tests/db_pg/test_session_purge_pg.py`, extend the account-purge test so it ingests one telemetry session for the purged user and asserts `report.client_sessions == 1`. In `tests/test_retention_prune.py`, assert the two new trails appear in the sweep result.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_client_sessions_pg.py -k "purge or prune or batch" tests/db_pg/test_session_purge_pg.py tests/test_retention_prune.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

Repository (partition names come only from `_PARTITIONED` tables and dates; quote through `quote_ident`):

```python
    def purge_owner(self, user_id: str) -> int:
        with self._engine.begin() as conn:
            sessions = conn.execute(
                sa.text("select id, part from client_sessions where owner_user_id = :u"), {"u": user_id}
            ).all()
            for sid, part in sessions:
                conn.execute(sa.text("delete from client_session_events where part = :p and session_id = :s"), {"p": part, "s": sid})
            conn.execute(sa.text("delete from client_sessions where owner_user_id = :u"), {"u": user_id})
            conn.execute(sa.text("delete from telemetry_batches where owner_user_id = :u"), {"u": user_id})
        return len(sessions)

    def prune_sessions(self, retention_days: int, *, now: datetime | None = None) -> int:
        if retention_days <= 0:
            return 0
        current = _utc(now)
        cutoff = current - timedelta(days=retention_days)
        late = cutoff - timedelta(days=31)
        removed = 0
        with self._engine.begin() as conn:
            months = conn.execute(
                sa.text(
                    "select part, count(*) as total, count(*) filter (where last_received_at < :cutoff) as expired "
                    "from client_sessions where part < :this_month group by part"
                ),
                {"cutoff": cutoff, "this_month": current.date().replace(day=1)},
            ).all()
            for part, total, expired in months:
                if expired == total:
                    conn.execute(sa.text("delete from client_sessions where part = :p"), {"p": part})
                    name = f"client_session_events_{part.strftime('%Y_%m')}"
                    conn.execute(sa.text(f"drop table if exists {quote_ident(name)}"))
                    removed += total
                elif expired and part < late.date():
                    ids = [r[0] for r in conn.execute(
                        sa.text("select id from client_sessions where part = :p and last_received_at < :cutoff"),
                        {"p": part, "cutoff": cutoff},
                    )]
                    conn.execute(sa.text("delete from client_session_events where part = :p and session_id = any(:ids)"), {"p": part, "ids": ids})
                    conn.execute(sa.text("delete from client_sessions where id = any(:ids)"), {"ids": ids})
                    removed += len(ids)
        return removed

    def drop_batches_before(self, day: date) -> int:
        dropped = 0
        with self._engine.begin() as conn:
            names = [r[0] for r in conn.execute(
                sa.text(
                    "select c.relname from pg_inherits i join pg_class c on c.oid = i.inhrelid "
                    "join pg_class p on p.oid = i.inhparent where p.relname = 'telemetry_batches'"
                )
            )]
            for name in names:
                stamp = name.removeprefix("telemetry_batches_")
                try:
                    partition_day = datetime.strptime(stamp, "%Y_%m_%d").date()
                except ValueError:
                    continue
                if partition_day < day:
                    conn.execute(sa.text(f"drop table {quote_ident(name)}"))
                    dropped += 1
        return dropped
```

`src/session_purge.py`: add `client_sessions: int = 0` to `PurgeReport` (and to `add`/`as_params` the way the other counters are), and in `purge_user`:

```python
    report.client_sessions += _attempt(report, "client_sessions", lambda: client_sessions_repo().purge_owner(user_id))
```

(import `client_sessions_repo` with the other repos; `_attempt` already turns `RequiresPostgresBackend` into `0`).

`src/audit_retention.py`: two pruners in the PG-only shape and their `_TRAIL_PRUNERS` entries:

```python
def _prune_client_sessions(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, client_sessions_repo
        try:
            repo = client_sessions_repo()
        except RequiresPostgresBackend:
            return 0
    return repo.prune_sessions(days)


def _prune_telemetry_batches(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, client_sessions_repo
        try:
            repo = client_sessions_repo()
        except RequiresPostgresBackend:
            return 0
    from datetime import UTC, datetime, timedelta
    return repo.drop_batches_before((datetime.now(UTC) - timedelta(days=days)).date())
```

```python
    "client_sessions": _prune_client_sessions,
    "telemetry_batches": _prune_telemetry_batches,
```

`app/api/admin.py::run_retention_prune` windows: `"client_sessions": get_session_transcripts_retention_days(), "telemetry_batches": 7,`. Update the `retention:` table in `docs/observability.md` with both trails.

- [ ] **Step 4: Run them to see them pass**

Run: same as Step 2.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/repositories/client_sessions_pg.py src/session_purge.py src/audit_retention.py app/api/admin.py docs/observability.md tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_session_purge_pg.py tests/test_retention_prune.py
git commit -m "feat(session-telemetry): account purge, session retention and 7-day raw batches"
```

---

### Task 9: Glossary, changelog, live check, draft PR

**Files:**
- Modify: `GLOSSARY.md`
- Create: `changelog.d/session-telemetry-ingest.md`

- [ ] **Step 1: Glossary**

Add a `## Session Telemetry` area (one-line blurb: "Coding-agent sessions Agnes receives over OpenTelemetry.") with entries in the file's format:

```markdown
**Client Identity**:
Who a coding-agent client says it is — an account id, an e-mail, or an install id — recorded when a session arrives with a shared token. An admin assigns it to an account.
_Avoid_: user, device

**Claimed Owner**:
The account a session is attributed to on a client's word (an e-mail sent with a shared token), not on a person's own token. Replaced when the person's own token or upload arrives.
_Avoid_: verified owner, assumed owner

**Telemetry Token**:
A token that only the session telemetry endpoint accepts. The only token that may never expire.
_Avoid_: OTEL key, ingest key
```

Run the `agnes-domain-language` skill's checks on the three terms before committing.

- [ ] **Step 2: Changelog fragment**

```markdown
### Added

- `POST /api/otlp/v1/{signal}` receives Claude Code and Codex sessions over OpenTelemetry (Postgres app-state only). Any valid token authenticates; a new `telemetry`-scoped token works only here and may be minted without an expiry. Sessions sent with a shared token are attributed by the client's e-mail as a claimed owner, and admins assign unknown client identities with `GET /api/admin/telemetry/ingest`, `GET/PUT/DELETE /api/admin/telemetry/identities…`, `agnes admin telemetry ingest-status|identities|assign|unassign` and the matching MCP tools. Account purge and transcript retention cover the new store; raw batches are kept 7 days.
```

- [ ] **Step 3: Live check and Linux load measurement**

- Run the app locally against a throwaway Postgres (the dev setup in `CLAUDE.md`), mint a `telemetry` token for a person and one for a service account, and point a real Claude Code and a real Codex session at `http://127.0.0.1:<port>/api/otlp` with the variables from the spec's appendix (person token), then once with the service-account token and `OTEL_RESOURCE_ATTRIBUTES=agnes.user=<an account e-mail>`. Check `agnes admin telemetry ingest-status` and `identities`, assign the shared session's identity, and record the numbers in the PR body.
- In the `python:3.13-slim` container (read-only bind mount of the worktree, `--memory=1g`), run the route under a burst of 100 and of 300 simultaneous 4 MB bodies; record peak memory, `503` count and failures in the PR body. A crash or unbounded memory is a blocker.

- [ ] **Step 4: Guards and draft PR**

Run: `python3 scripts/verify_syncmap.py`, `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py -q`, and `make update-openapi-snapshot` if `tests/test_openapi_snapshot.py` fails.

```bash
git add GLOSSARY.md changelog.d/session-telemetry-ingest.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "docs(session-telemetry): glossary terms and changelog"
git push -u origin HEAD
gh pr create --draft --title "Session telemetry ingest: OTLP endpoint, tokens, ownership" --body-file <body file>
```

---

## Not in this part

- Projection into the session overviews, merge with uploaded files, viewer fallback (Part 3).
- `agnes telemetry enable` and the managed-machine guide (spec 2).
- A separate container for the endpoint.
