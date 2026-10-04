# Wallet Shared Purchased Access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An agent buys prepaid access from Apify under its Spending Mandate without ever seeing the token, shares it within its Funding User's reach, and every agent and person it is shared with can call Apify's tools through Agnes, with usage, expiry, revocation and balance visible to finance.

**Architecture:** A reviewed Access Adapter (`apify`) pins the purchase URL, credential location, MCP endpoint, balance endpoint and a bounded tool set. `WalletService.purchase` gains a purchase kind: for `access`, the response goes to the adapter before persistence, the purchase row keeps metadata only and the body becomes an encrypted recovery copy. Postgres-only records (`purchased_access`, groups, credential generations, `access_usage`) own the commercial facts; an `mcp_sources` row is the deny-by-default execution and connection-scope projection, outside every generic MCP path. The adapter's tools are foundation and native-runtime tools registered at startup; every surface calls one REST route whose executor authorizes, checks expiry and revocation, resolves the exact credential, connects only to the pinned public HTTPS origin, scrubs the result and records usage before and after dispatch.

**Tech Stack:** FastAPI, SQLAlchemy 2 + Alembic (Postgres only), the MCP Python SDK 1.29 client (`streamablehttp_client(httpx_client_factory=…)`), `src/net/ssrf_safe_client.py`, `jsonschema`, Typer CLI, worker `JobKind`, React SPA (`web/`).

**Spec:** `docs/superpowers/specs/2026-10-03-wallet-shared-access-design.md` (decision: `docs/adr/0011-purchased-access-as-mcp-source.md`; builds on ADR-0002–0005 and `docs/superpowers/plans/2026-10-02-agent-wallet-mvp.md`).

## Global Constraints

- Postgres-only app-state: models in `src/models/wallet_access.py`, one Alembic revision `0188_wallet_purchased_access` (`down_revision = "0187_artifact_form_responses"`; re-check the head on `origin/main` before writing it and take the next free number), repo `src/repositories/wallet_access_pg.py` registered PG-only as `"wallet_access"`, reached only via `wallet_access_repo()`. On DuckDB every new route answers the typed `501 requires_postgres_backend`. `mcp_sources` and `tool_registry` (frozen DuckDB↔PG pairs) get no schema change.
- No comments in added code. Why goes in the PR description.
- Money is `int` USDC atomic units below the API boundary, USD decimal strings at it, converted only in `src/wallet/units.py`. No `float`.
- Settings: `wallet:` keys read with `get_value("wallet", key, default=...)` inside the function that uses them, declared in `_KNOWN_FIELDS["wallet"]`: `access_call_timeout_seconds` 60, `access_max_result_bytes` 1048576, `access_expiry_notice_hours` 48, `access_low_balance_usd` "0.5", `access_balance_poll_minutes` 60, `access_recovery_retention_days` 15, `access_usage_unknown_after_seconds` 300. No new environment variable, switch, Terraform or Secret Manager entry.
- Vault rows only: `wallet_access/credential/<generation_id>` (the token) and `wallet_access/recovery/<purchase_id>` (base64 response body). Read per call through `system_secrets_repo()`. Never logged, never returned by any route, never in an audit record.
- Buying is gated by `require_wallet_spending_enabled()` (the `wallet` switch) and the mandate rules of ADR-0003. Calling, listing and finance are not gated by the switch.
- Release one ships exactly one adapter, `apify`, on network `base` (Base mainnet). The agent never supplies a URL, JSON pointer, MCP endpoint or balance URL. `paid_fetch` stays open to any merchant.
- Destination rule for every purchased-access connection: `https` only, public address only (`private_networks="refuse"`, independent of `ssrf_allowed_hosts` and of the `mcp.source_url_*` switches), the connection pinned to the resolved address, `follow_redirects=False`, and every request's origin equal to the adapter's pinned origin for that endpoint.
- Owner pair `(buying_agent_id, funding_user_id)`; managers are only that agent acting for that Funding User, or that Funding User with `require_human_credential`. Finance is `require_human_credential` + `require_resource_access(ResourceType.WALLET, "default")` (admins pass).
- New tables carry no foreign keys to `users`, `agents`, groups or chat sessions (history survives deletions), matching ADR-0004.
- Every new route declares audit posture in `src/audit_posture.py`; every action is in `src/audit_events.py` `CATALOG`; every endpoint is in the triple-surface map (`tests/test_documentation_api_triple_surface.py` `_COHORT` or `_EXEMPT`) and the smoke `COVERED_ROUTES` (`tests/db_pg/test_endpoints_smoke.py`); `docs/api-reference.md`, the OpenAPI snapshot and `web/src/api/schema.d.ts` updated with the routes.
- Agent PAT access is an exact (method, path-template) allowlist extension in `app/auth/pat_resolver.py`, never a prefix.
- Glossary words only: Access Adapter, Purchased Access, Access Usage, Merchant (never "vendor"), Funding User, Wallet Purchase, Spending Mandate.
- Tests use `shared_app` / `seeded_app`; PG tests live under `tests/db_pg/`. Executors run `--lane impacted` only; the single `fast` lane runs once before the push.

## Review Focus

1. **Replay leakage:** a `paid_fetch` (REST, MCP, native tool, CLI) that reuses an access purchase's idempotency key, or targets the adapter's purchase URL directly, must never return the token. Task 3 `test_paid_fetch_never_replays_access_purchase`, `test_paid_fetch_to_adapter_purchase_url_refused`.
2. **Endpoint substitution:** a redirect, an SSE `endpoint` event naming another origin, or DNS answering a private address on the second lookup must not carry the bearer anywhere but the pinned public origin. Task 4 `test_pinned_transport_refuses_cross_origin_and_redirect`, `test_sse_endpoint_on_other_origin_refused`, `test_dns_rebinding_to_private_address_refused`.
3. **Cross-human management:** one shared agent serves users A and B; the agent acting for B, or the agent's owner who is neither, cannot change A's access sharing, renew or revoke it. Task 5 `test_manager_is_exactly_agent_for_funding_user`, Task 9 `test_agent_pat_of_owner_cannot_manage_other_funding_users_access`.
4. **Narrowing never reopens:** removing the last group, or the Funding User leaving a shared group, leaves the access usable only by the owner pair; nothing falls back to "no grant means everyone". Task 5 `test_empty_sharing_is_owner_pair_only`, `test_group_share_ends_when_funding_user_leaves_group`, Task 6 `test_purchased_source_never_visible_through_generic_grants`.
5. **Restart-free discovery:** an agent buys access on replica 1 and, in the same session, another user's agent calls it through replica 2 over the Streamable transport with no restart or re-registration. Task 10 `test_bought_access_callable_without_reregistration` (two `create_app()` instances sharing one database, the second started before the purchase).

---

### Task 1: Glossary, settings, refusals and the Apify adapter (pure)

**Files:**
- Create: `src/wallet/access_adapters.py`
- Modify: `GLOSSARY.md` (`## Agent Wallet` area), `src/wallet/refusals.py`, `app/api/admin.py` (`_KNOWN_FIELDS["wallet"]`), `config/instance.yaml.example` (`wallet:` keys)
- Test: `tests/wallet/test_access_adapters.py`, `tests/test_wallet_switch.py`

**Interfaces:**
- Produces:
  - `Refusal` members: `access_adapter_unknown`, `access_network_unavailable`, `access_not_offered`, `use_buy_access`, `access_provisioning_failed`, `renewal_in_flight`, `access_revoked`, `access_not_found`, `not_access_manager`, `sharing_beyond_reach`, `sharing_locked`, `invalid_access_amount`.
  - `AdapterTool(exposed_name: str, upstream_name: str, description: str, input_schema: dict, mutating: bool)`, `ExtractedCredential(token: str, expires_at: datetime, balance_atomic: int | None)`, `AccessExtractionFailed(Exception)` with `reason: str` (never containing body text) — frozen dataclasses.
  - `AccessAdapter(key, display_name, network_key, purchase_base_url, mcp_endpoint, balance_url, min_amount_atomic, max_lifetime: timedelta, max_response_bytes, tools: tuple[AdapterTool, ...])` with `purchase_url(amount_atomic: int) -> str`, `extract(status: int, headers: dict[str, str], body: bytes, now: datetime) -> ExtractedCredential`, `parse_balance(body: bytes) -> int | None`.
  - `ADAPTERS: Mapping[str, AccessAdapter]`, `adapter_for(key: str) -> AccessAdapter` (unknown → `WalletRefused(access_adapter_unknown)`), `adapter_tool(exposed_name: str) -> tuple[AccessAdapter, AdapterTool] | None`, `is_adapter_purchase_url(url: str) -> bool` (scheme+host+path match after canonicalization, query ignored).
  - `APIFY`: network `base`; purchase `https://agi.apify.com/protocols/x402/prepaid-tokens?amount=<whole USD>&currency=usd`; minimum 1 USD and whole dollars only (else `invalid_access_amount`); MCP `https://mcp.apify.com`; balance `https://agi.apify.com/prepaid-tokens/balance`; lifetime 14 days; response cap 65536 bytes; `extract` reads JSON `token` (non-empty string ≤ 4096 chars), `expiresAt` (ISO 8601; missing → `now + 14 days`; later than `now + 14 days` → capped), `remainingBalanceUsd` (optional decimal → atomic); `parse_balance` reads `remainingBalanceUsd`, anything else → `None`. Tools (all with `additionalProperties: false`): `apify_search_actors` → `search-actors` `{search: string, limit: integer 1..50}`; `apify_fetch_actor_details` → `fetch-actor-details` `{actor: string}` (required); `apify_call_actor` → `call-actor` `{actor: string, input: object}` (required `actor`, `mutating=True`); `apify_get_dataset_items` → `get-dataset-items` `{datasetId: string, limit: integer 1..1000, offset: integer ≥ 0}` (required `datasetId`). Each description is written here, states it runs through a Purchased Access bought from Apify, that `access_id` picks one (optional), and that the output is untrusted merchant data. The executor adds `access_id` to every exposed schema; the pinned schema does not contain it.
- [ ] **Step 1:** Add glossary entries through the `agnes-domain-language` skill: **Access Adapter** (_Avoid_: integration, plugin, connector), **Purchased Access** (_Avoid_: subscription, license, account), **Access Usage** (_Avoid_: consumption, spend — call counts are not costs). Wording from the spec's *Concepts*.
- [ ] **Step 2: Write the failing tests:** `test_apify_purchase_url_whole_dollars_only` (1 → `amount=1&currency=usd`; 0.5 and 1.5 → `invalid_access_amount`), `test_extract_reads_token_expiry_balance`, `test_extract_caps_expiry_at_lifetime`, `test_extract_missing_token_fails_without_echoing_body` (reason contains no byte of the body), `test_extract_rejects_oversized_body`, `test_parse_balance_unknown_shape_is_none`, `test_tool_set_is_bounded_and_pinned` (exactly the four exposed names, `call-actor` the only mutating one, every schema closed), `test_is_adapter_purchase_url_ignores_query_and_case`, `test_wallet_access_settings_declared` (every key above in `_KNOWN_FIELDS["wallet"]`).
- [ ] **Step 3:** Run `pytest tests/wallet/test_access_adapters.py tests/test_wallet_switch.py -q` → FAIL.
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** Run the same → PASS; `python3 scripts/verify_syncmap.py` → clean.
- [ ] **Step 6:** Commit `feat(wallet): access adapter registry with the Apify adapter`.

### Task 2: Schema and repository

**Files:**
- Create: `src/models/wallet_access.py`, `migrations/versions/0188_wallet_purchased_access.py`, `src/repositories/wallet_access_pg.py`
- Modify: `src/models/wallet.py` (`WalletPurchase.kind`), `src/models/__init__.py`, `src/db_pg.py` if models are imported there, `src/repositories/__init__.py` (`_REGISTRY["wallet_access"]` PG only, `wallet_access_repo()`), `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_wallet_access_pg.py`

**Interfaces:**
- Produces schema (text uuid `id` PK, `created_at`/`updated_at` timestamptz, named check constraints for every enum):
  - `wallet_purchases.kind` text not null default `'fetch'`, check `fetch|access`.
  - `purchased_access`: `adapter`, `buying_agent_id`, `funding_user_id`, `mcp_source_id` unique nullable, `first_purchase_id`, `status` (`provisioning|active|provisioning_failed|expired|revoked`), `share_everyone` bool default false, `sharing_locked_by` nullable, `sharing_locked_at` nullable, `revoked_by`, `revoked_at`, `revoked_reason` nullable, `expires_at` nullable. Indexes `(funding_user_id)`, `(buying_agent_id)`, `(status, expires_at)`.
  - `purchased_access_groups`: `access_id`, `group_id`, `added_by`, `added_at`; PK `(access_id, group_id)`.
  - `access_credentials`: `access_id`, `generation` int, `purchase_id` unique, `vault_key`, `status` (`pending|active|superseded|failed`), `failure_reason` nullable, `expires_at` nullable, `activated_at` nullable, `balance_atomic` nullable bigint, `balance_status` (`ok|unknown`) nullable, `balance_observed_at` nullable, `recovery_vault_key` nullable, `recovery_expires_at` nullable. Unique `(access_id, generation)`; partial unique `(access_id)` where `status='active'`; partial unique `(access_id)` where `status='pending'` (one renewal at a time).
  - `access_usage`: `access_id`, `credential_id`, `purchase_id`, `mcp_source_id`, `tool`, `caller_user_id` nullable, `agent_id` nullable, `session_id` nullable, `turn_id` nullable, `transport` (`rest|mcp|agent_runtime|cli|admin_test`), `authorization_basis` jsonb (`{"kind": "owner"|"groups"|"everyone", "group_ids": [...]}`), `state` (`started|finished`), `outcome` nullable (`ok|denied|upstream_error|timeout|cancelled|unknown`), `error_code` nullable, `started_at`, `finished_at` nullable, `latency_ms` nullable. Indexes `(access_id, started_at)`, `(state, started_at)`, `(caller_user_id, started_at)`, `(agent_id, started_at)`.
- Produces repo methods (`WalletAccessPgRepository`):
  - `create_access(*, adapter, buying_agent_id, funding_user_id, first_purchase_id, share_everyone, group_ids, added_by) -> dict` (status `provisioning`, groups in the same transaction).
  - `get_access(access_id) -> dict | None` (includes `group_ids: list[str]`), `access_for_source(mcp_source_id) -> dict | None`, `purchased_source_ids() -> frozenset[str]`, `access_by_first_purchase(purchase_id) -> dict | None`.
  - `list_accesses(*, adapter=None, statuses=None, funding_user_id=None) -> list[dict]`.
  - `set_mcp_source(access_id, mcp_source_id) -> None`.
  - `replace_sharing(access_id, *, share_everyone, group_ids, by, expect_unlocked: bool) -> bool` (one transaction, row lock on `purchased_access`; returns False when `expect_unlocked` and locked, or when revoked).
  - `lock_sharing(access_id, by) -> None`, `unlock_sharing(access_id) -> None`, `revoke(access_id, by, reason) -> bool` (conditional on not already revoked; sets status `revoked`).
  - `add_credential(access_id, purchase_id, vault_key, recovery_vault_key, recovery_expires_at) -> dict` (next generation, `pending`; violating the pending unique raises `RenewalInFlight`).
  - `activate_credential(credential_id, expires_at, balance_atomic) -> bool` — one transaction: refuses when the access is `revoked`; previous `active` → `superseded`; this → `active`; access `status='active'`, `expires_at` updated.
  - `fail_credential(credential_id, reason) -> None` (credential `failed`; access `provisioning_failed` when it has no active credential).
  - `active_credential(access_id) -> dict | None`, `credentials(access_id) -> list[dict]`.
  - `record_balance(credential_id, balance_atomic: int | None, observed_at) -> None` (`None` → `balance_status='unknown'`, previous value kept).
  - `start_usage(**fields) -> str`, `finish_usage(usage_id, outcome, error_code, finished_at) -> bool` (conditional on `state='started'`), `record_denied(**fields) -> str`, `mark_stale_usage_unknown(older_than) -> int`.
  - `usage_summary(*, access_id=None, since=None, until=None, group_by: Literal["user","agent","group","access","tool"]) -> list[dict]` (counts per outcome; `group` expands `authorization_basis.group_ids`, so a call counted under two groups appears under both and the total is labelled as overlapping).
  - `expire_due(now) -> list[dict]` (`active` with `expires_at <= now` → `expired`, returns them), `expiring_between(start, end) -> list[dict]`, `recovery_due(now) -> list[dict]`, `clear_recovery(credential_id) -> None`.
- [ ] **Step 1: Write the failing tests:** `test_create_access_with_groups_atomic`, `test_replace_sharing_replaces_whole_set`, `test_replace_sharing_refused_when_locked_or_revoked`, `test_one_active_and_one_pending_credential`, `test_activate_supersedes_previous_atomically`, `test_activate_refused_after_revoke`, `test_revoke_is_sticky` (a later `replace_sharing` and `activate_credential` change nothing), `test_finish_usage_conditional`, `test_mark_stale_usage_unknown`, `test_usage_summary_group_overlap`, `test_record_balance_unknown_keeps_last_value`, `test_purchase_kind_defaults_to_fetch`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_pg.py -q` → FAIL.
- [ ] **Step 3:** Write models, revision (true-inverse downgrade), repo, registration.
- [ ] **Step 4:** Run `pytest tests/db_pg/test_wallet_access_pg.py tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access schema and repository`.

### Task 3: Credential containment in the purchase flow

Depends on: Task 1, Task 2.

**Files:**
- Modify: `src/wallet/service.py`, `src/repositories/wallet_pg.py` (`reserve_purchase` stores `kind`; `get_purchase_by_key` returns it), `app/api/wallet_purchases.py`, `app/api/wallet_finance.py` (purchase views and CSV)
- Test: `tests/db_pg/test_wallet_access_purchase_pg.py`, `tests/db_pg/test_wallet_finance.py`

**Interfaces:**
- Consumes: `AccessAdapter` (Task 1); `wallet_purchases.kind` (Task 2).
- Produces:
  - `AccessCapture` protocol: `capture(purchase_id: str, status: int | None, headers: dict[str, str], body: bytes | None) -> None` — called by `_deliver` for every response of an access purchase, **before** `record_send`; it writes the recovery copy to the vault (`wallet_access/recovery/<purchase_id>`, overwritten by a later delivered response) and keeps the latest delivered response in memory for the caller.
  - `PurchaseRequest.kind: Literal["fetch", "access"] = "fetch"` and `PurchaseRequest.access_fingerprint: str | None = None` (Task 7 passes `sha256(kind, adapter, amount_atomic, renew_access_id)`; it replaces the request fingerprint for idempotency).
  - `WalletService.purchase(spender, req, capture: AccessCapture | None = None)`; `capture` is required when `req.kind == "access"` and forbidden otherwise.
  - Behaviour for `kind="access"`: `record_send` gets sanitized headers (`content-type`, `content-length`, payment-response headers only), `response_body=None`, the body's SHA-256 and size; `PurchaseOutcome.body` is always `None` and `headers` sanitized; a non-402 first response → `WalletRefused(access_not_offered)`, body discarded unrecorded; quote returns terms only.
  - `_replay`: a stored row whose `kind` differs from the request's → `idempotency_conflict`; an `access` row is never turned into an outcome with a body.
  - `purchase` with `kind="fetch"` and `is_adapter_purchase_url(req.url)` → `WalletRefused(use_buy_access)` before any request.
  - Finance purchase views (`/api/admin/wallet/purchases`, CSV, `wallet_purchases` MCP) gain a `kind` column; for `access` rows they show no response fields beyond status, size and hash.
- [ ] **Step 1: Write the failing tests** (fake merchant from `tests/wallet/fake_merchant.py` scripted to return Apify-shaped JSON after payment): `test_access_purchase_never_persists_body` (row's `response_body` and `response_headers` hold no token substring), `test_access_outcome_has_no_body`, `test_capture_runs_before_record_send` (a capture that raises leaves no `record_send`), `test_recovery_copy_written_to_vault`, `test_paid_fetch_never_replays_access_purchase` (same funding user + key, `kind="fetch"` → `idempotency_conflict`, no body), `test_paid_fetch_to_adapter_purchase_url_refused`, `test_unpaid_access_response_refused_and_discarded`, `test_access_idempotency_bound_to_fingerprint` (same key, different amount → `idempotency_conflict`), `test_finance_csv_shows_kind_without_access_body`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_purchase_pg.py tests/db_pg/test_wallet_finance.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `tests/db_pg/test_wallet_service_pg.py tests/db_pg/test_wallet_purchases_api.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): contain access purchase responses before persistence`.

### Task 4: Pinned connection, scrubbing and fail-closed credentials

Depends on: Task 2 (`access_for_source`, `purchased_source_ids`).

**Files:**
- Create: `src/wallet/access_network.py`
- Modify: `connectors/mcp/client.py` (`_open_session`, `list_tools_async`, `call_tool_async`, `resolve_source_credential`)
- Test: `tests/wallet/test_access_network.py`, `tests/test_mcp_client_pinned.py`

**Interfaces:**
- Produces:
  - `PinnedConnection(endpoint: str, token: str, timeout_s: float)` frozen dataclass; `pinned_http_client_factory(conn: PinnedConnection) -> McpHttpClientFactory` returning an `httpx.AsyncClient` built on `SSRFGuardAsyncTransport(https_only=True, private_networks="refuse")` wrapped by `PinnedOriginTransport(origin)` that raises `DestinationRefused(reason)` for any request whose `scheme://host:port` differs from the pinned origin; `follow_redirects=False`; a 3xx response is `DestinationRefused("redirect")`.
  - `pinned_get(url: str, token: str, timeout_s: float, max_bytes: int) -> tuple[int, bytes]` (same transport, for the balance endpoint).
  - `scrub(text: str, secrets: Iterable[str]) -> str` replacing each secret's raw, URL-encoded, base64 and base64url forms with `[credential removed]`; `scrub_value(value: Any, secrets) -> Any` recursive over dict/list/str.
  - `class DestinationRefused(Exception)` with `reason`.
  - `connectors/mcp/client.py`: `call_tool_async(..., pinned: PinnedConnection | None = None)` and `list_tools_async(..., pinned=...)`; with `pinned`, `_open_session` uses `pinned.endpoint` (http or sse per the source's `transport`), headers exactly `{"Authorization": f"Bearer {pinned.token}"}`, the pinned client factory, and never consults `resolve_source_credential`, the session pool, `agent_credentials` or OAuth.
  - `resolve_source_credential(source, ...)` raises `PurchasedSourceRequiresExecutor` when `source["id"]` is in `wallet_access_repo().purchased_source_ids()`. On the DuckDB backend (`RequiresPostgresBackend`) the set is empty, since no purchased source can exist. On any other lookup error it raises for every source shaped like a purchased one (`transport` http/sse, `auth_method='bearer'`, `scope='shared'`, no `mcp_secrets` row) and resolves the rest as before.
- [ ] **Step 1: Write the failing tests:** `test_pinned_transport_refuses_cross_origin_and_redirect`, `test_sse_endpoint_on_other_origin_refused` (fake SSE server announcing `endpoint: https://evil.example/messages`), `test_dns_rebinding_to_private_address_refused` (resolver returns public then `10.0.0.5`; second request refused, bearer never sent), `test_plain_http_refused`, `test_allowed_hosts_setting_does_not_relax_pinned_policy`, `test_scrub_removes_raw_urlencoded_base64_forms`, `test_pinned_session_sends_only_given_bearer` (an `agent_credentials` row and an `mcp_secrets` row for the source are ignored), `test_generic_resolution_fails_closed_for_purchased_source`.
- [ ] **Step 2:** Run `pytest tests/wallet/test_access_network.py tests/test_mcp_client_pinned.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/ -k "mcp_client or source_url" -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): pinned connections and credential scrubbing for purchased access`.

### Task 5: Ownership, sharing and reach

Depends on: Task 2.

**Files:**
- Create: `src/wallet/access_policy.py`
- Test: `tests/db_pg/test_wallet_access_policy_pg.py`

**Interfaces:**
- Consumes: `wallet_access_repo()`; `app.auth.access._user_group_ids`; `users_repo()` (active flag); `connection_scope_ids` and `CallerAuthority` (`app/api/mcp_policy.py`).
- Produces:
  - `AccessActor(user_id: str | None, agent_id: str | None, funding_user_id: str | None, human: bool)` — built by routes: an agent run (session or agent PAT) → `agent_id` + its Funding User (ADR-0003 / `require_wallet_spender`), `human=False`; a person with `require_human_credential` → `user_id`, `human=True`.
  - `is_manager(access: dict, actor: AccessActor) -> bool` — `actor.agent_id == access.buying_agent_id and actor.funding_user_id == access.funding_user_id`, or `actor.human and actor.user_id == access.funding_user_id`.
  - `SharingSpec(everyone: bool, group_ids: frozenset[str])`; `parse_sharing(values: list[str]) -> SharingSpec` (`self`, `group:<id>`, `everyone`; `self` alone or empty → no groups).
  - `set_sharing(access_id, spec, actor) -> dict` — `access_not_found`, `access_revoked`, `not_access_manager`, `sharing_beyond_reach` (a group the Funding User is not in, or an inactive Funding User), `sharing_locked` (only when widening a locked access); then `replace_sharing`. Audited by the caller.
  - `finance_narrow(access_id, spec, by) -> dict` (spec must be a subset of current, then `replace_sharing` + `lock_sharing`), `finance_unlock(access_id, by)`, `finance_revoke(access_id, by, reason)` (revoke, disable the MCP source, keep vault rows until expiry).
  - `AuthorizationBasis(kind: Literal["owner","groups","everyone"], group_ids: tuple[str, ...])`.
  - `authorize_call(access: dict, authority: CallerAuthority) -> AuthorizationBasis` raising `AccessDenied(code)` with codes `access_revoked`, `access_expired`, `access_not_active`, `access_not_shared_with_you`, `connection_not_in_scope`. Order: status and `expires_at` against now; Funding User active; owner pair (`authority.agent_id == buying_agent_id`, or no agent and `authority.user_id == funding_user_id`); else `share_everyone`; else groups in `(caller groups ∩ access groups ∩ Funding User's current groups)`; then for a restricted agent caller other than the buying agent, `connection_scope_ids(authority)` must be `None` or contain `access.mcp_source_id`. Admin status never short-circuits.
  - `usable_accesses(authority, adapter: str) -> list[dict]` — every access `authorize_call` would allow, ordered: owner pair first, then latest `expires_at`.
- [ ] **Step 1: Write the failing tests:** `test_manager_is_exactly_agent_for_funding_user` (shared agent with users A and B: the agent acting for B and the agent's owner C are not managers of A's access), `test_empty_sharing_is_owner_pair_only`, `test_sharing_beyond_reach_refused`, `test_everyone_always_within_reach`, `test_group_share_ends_when_funding_user_leaves_group` (no reconciler run needed), `test_inactive_funding_user_disables_access`, `test_recipient_cannot_manage`, `test_finance_narrow_locks_and_agent_cannot_widen`, `test_finance_revoke_is_sticky_against_set_sharing`, `test_admin_without_share_is_denied`, `test_selected_agent_needs_source_in_scope_except_buyer`, `test_usable_accesses_order`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_policy_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): ownership, sharing and reach for purchased access`.

### Task 6: Keep purchased sources out of generic MCP paths

Depends on: Task 2, Task 5 (`usable_accesses`).

**Files:**
- Modify: `app/api/mcp_policy.py` (`visible_mcp_source_ids`), `src/mcp_source_grants.py` (grandfather seed), `app/api/mcp_passthrough.py` (`visible_passthrough_sources`), `app/api/admin_mcp.py` (every `/mcp-sources/{source_id}*` and `/mcp-tools` create route for a purchased source), `app/api/admin_source_connections.py` if it mutates sources
- Test: `tests/db_pg/test_purchased_source_isolation_pg.py`

**Interfaces:**
- Consumes: `wallet_access_repo().purchased_source_ids()`, `access_for_source` (Task 2); `usable_accesses` (Task 5).
- Produces:
  - `visible_mcp_source_ids` subtracts `purchased_source_ids()` from both the granted and the ungated sets.
  - The grandfather seed skips purchased sources.
  - `visible_passthrough_sources(user)` adds the purchased sources of `usable_accesses(authority, any adapter)` with `purchased_access_id`, `adapter` and `expires_at`, so the agent builder's connection picker can offer them; admins see purchased sources in `GET /api/admin/mcp-sources` with `purchased_access_id` set and `editable: false`.
  - Admin mutating routes (`PUT`/`DELETE` source, `PUT`/`DELETE` secret, OAuth register/client, introspect, preview-introspect is unaffected, classify, test, materialize, grants add/remove, `POST /mcp-tools` on that source) → `409 {"error": "purchased_access_managed", "access_id": …}`.
- [ ] **Step 1: Write the failing tests:** `test_purchased_source_never_visible_through_generic_grants` (no grant rows → not visible; an Everyone grant row inserted directly → still not visible), `test_grandfather_seed_skips_purchased_source`, `test_admin_routes_refuse_purchased_source` (parametrized over every mutating route), `test_picker_lists_usable_purchased_sources_only`, `test_passthrough_tool_listing_has_no_purchased_tools`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_purchased_source_isolation_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/ -k "mcp_source_grant or passthrough or admin_mcp" -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased sources stay outside generic MCP grants and admin edits`.

### Task 7: Buying, provisioning and renewal

Depends on: Task 1, Task 2, Task 3, Task 4, Task 5.

**Files:**
- Create: `src/wallet/access.py`
- Test: `tests/db_pg/test_wallet_access_provisioning_pg.py`, `tests/wallet/fake_apify.py` (fake purchase endpoint, fake MCP server exposing the four upstream tools, fake balance endpoint; addresses injected through the pinned factory's resolver)

**Interfaces:**
- Consumes: `WalletService.purchase(..., capture=)` (Task 3), `AccessAdapter.extract` (Task 1), repo (Task 2), `list_tools_async(..., pinned=)` (Task 4), `parse_sharing`/`set_sharing` rules (Task 5), `mcp_sources_repo().upsert`.
- Produces:
  - `BuyAccessRequest(adapter: str, amount_usd: str, purpose: str, sharing: list[str], renew_access_id: str | None, idempotency_key: str, quote_only: bool = False)`.
  - `AccessView` dict: `{access_id, adapter, status, expires_at, balance_usd, balance_observed_at, balance_status, sharing: {everyone, group_ids, locked}, buying_agent_id, funding_user_id, purchase_id, purchase_state, tools: [exposed names], is_manager}` — the only shape any route returns; never a vault key or token.
  - `async buy_access(spender: Spender, req: BuyAccessRequest, *, service: WalletService) -> AccessView | PurchaseQuote`:
    1. `adapter_for`; wallet network must equal `adapter.network_key` else `access_network_unavailable`; amount checks; sharing parsed and checked against the Funding User's reach before paying.
    2. Renewal: the access must exist, not be revoked (`access_revoked`), and the spender must be its manager (`not_access_manager`); a pending credential → `renewal_in_flight`.
    3. `service.purchase(spender, PurchaseRequest(url=adapter.purchase_url(...), method="GET", kind="access", access_fingerprint=..., purpose, expected_deliverable=f"{adapter.display_name} prepaid access", max_amount_usd=amount_usd, ...), capture=…)`.
    4. Replay (the key already has a purchase): return the `AccessView` of the access that purchase created, never a body.
    5. New access: `create_access` (status `provisioning`), `upsert` an `mcp_sources` row (`name=f"purchased-{adapter.key}-{access_id[:8]}"`, `transport="http"`, `url=adapter.mcp_endpoint`, `auth_method="bearer"`, `scope="shared"`, `enabled=False`), `set_mcp_source`; renewal: reuse the access.
    6. `add_credential`; `provision(credential_id, captured_response)`.
  - `provision(credential_id: str, response: tuple[int, dict, bytes] | None = None) -> None` — body from the argument or the recovery vault row; `extract` → vault `wallet_access/credential/<credential_id>`; validate with `list_tools_async(source, pinned=PinnedConnection(adapter.mcp_endpoint, token, timeout))` and require every pinned `upstream_name` to be present; success → `activate_credential`, enable the MCP source, delete the recovery row, record the balance from the response; failure → `fail_credential(reason)`, notice `access.provisioning_failed` to finance (`enqueue_notice`), recovery row kept. The token never appears in a log line, exception or notice.
  - `async reprovision(access_id: str, by: str) -> AccessView` — re-runs `provision` for the latest `failed` credential that still has a recovery copy.
- [ ] **Step 1: Write the failing tests:** `test_buy_access_creates_disabled_then_active_source`, `test_buy_access_returns_no_token_anywhere` (serialize the view, the audit params, captured logs and notices: no token substring), `test_extraction_failure_is_paid_provisioning_failed` (purchase stays `signed`; access `provisioning_failed`; finance notice; recovery row kept), `test_reprovision_from_recovery_copy`, `test_validation_requires_pinned_tools`, `test_retry_returns_same_access`, `test_network_mismatch_refused_before_paying`, `test_sharing_checked_before_paying`, `test_renewal_creates_new_generation_and_supersedes_after_validation`, `test_failed_renewal_keeps_previous_generation_active`, `test_concurrent_renewals_one_wins` (`renewal_in_flight`), `test_renewal_of_revoked_access_refused`, `test_renewal_by_non_manager_refused`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_provisioning_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): buy, provision and renew purchased access`.

### Task 8: Access executor and usage ledger

Depends on: Task 2, Task 4, Task 5.

**Files:**
- Create: `src/wallet/access_executor.py`
- Test: `tests/db_pg/test_wallet_access_executor_pg.py`

**Interfaces:**
- Consumes: `authorize_call`, `usable_accesses` (Task 5); `PinnedConnection`, `scrub_value`, `DestinationRefused` (Task 4); `call_tool_async(..., pinned=)`; repo usage methods (Task 2); `adapter_tool` (Task 1); `check_rate_limit` (`app/api/mcp_policy.py`, keyed on the access's source and the caller).
- Produces:
  - `CallContext(authority: CallerAuthority, session_id: str | None, turn_id: str | None, transport: str)`.
  - `AccessCallResult(ok: bool, access_id: str | None, usage_id: str | None, text: str | None, data: Any, truncated: bool, error: str | None)`.
  - `async execute(exposed_tool: str, arguments: dict, ctx: CallContext, access_id: str | None = None) -> AccessCallResult`:
    1. `adapter_tool` → else `access_tool_unknown`. Pop `access_id` from arguments; validate the rest against the pinned schema with `jsonschema` → `invalid_arguments`.
    2. Resolve the access (given id or first of `usable_accesses`); none → `no_purchased_access`. `authorize_call`; a denial writes `record_denied` and returns the code.
    3. `active_credential` and its vault row; missing → `credential_unavailable` (recorded as denied).
    4. `start_usage` (state `started`, basis) committed **before** dispatch.
    5. `call_tool_async(source, upstream_name, arguments, pinned=PinnedConnection(...))` under `asyncio.wait_for(access_call_timeout_seconds)`.
    6. Finalize: ok → `ok`; upstream `is_error` → `upstream_error`; `TimeoutError` → `timeout`; `CancelledError` → `cancelled` (re-raised after finalizing); `DestinationRefused` → `upstream_error` with code `destination_refused`; any other exception → `upstream_error`. A failure to finalize is logged (metadata only) and left for the reconciler to mark `unknown`; the call is never retried.
    7. Result: `scrub_value` with every generation's token of the access, capped at `access_max_result_bytes` (`truncated`). Errors carry only the code. Log lines carry ids, tool, outcome and exception type name only.
- [ ] **Step 1: Write the failing tests:** `test_usage_row_exists_before_dispatch` (the fake MCP tool reads the ledger during the call and sees a `started` row), `test_outcomes_ok_error_timeout_cancelled`, `test_denied_call_recorded_with_code`, `test_expired_or_revoked_refused_at_dispatch` (expiry passes between two calls with no reconciler run), `test_exact_credential_only` (an `mcp_secrets` row for the source with another token is never sent), `test_result_scrubbed_of_all_generations`, `test_errors_never_carry_upstream_text_or_token`, `test_arguments_validated_against_pinned_schema`, `test_ledger_has_no_arguments_or_bodies`, `test_basis_records_overlapping_groups`, `test_rate_limit_applies`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_executor_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): one executor and usage ledger for purchased access`.

### Task 9: REST and CLI for agents and users

Depends on: Task 5, Task 7, Task 8.

**Files:**
- Create: `app/api/wallet_access.py`
- Modify: `app/main.py`, `app/auth/pat_resolver.py`, `cli/commands/wallet.py`, `src/audit_events.py`, `src/audit_posture.py`, triple-surface map, smoke `COVERED_ROUTES`, `docs/api-reference.md`, OpenAPI snapshot, `web/src/api/schema.d.ts`
- Test: `tests/db_pg/test_wallet_access_api.py`, `tests/test_cli_wallet.py`

**Interfaces:**
- Consumes: `require_wallet_spender` (`app/api/wallet_purchases.py`), `buy_access`, `reprovision` (Task 7), `set_sharing` (Task 5), `execute` (Task 8).
- Produces:
  - `POST /api/v1/wallet/access` `{adapter, amount_usd, purpose, sharing?, renew_access_id?, idempotency_key, quote_only?}` — `require_wallet_spending_enabled` + `require_wallet_spender` (agent session, agent PAT or the MCP bridge; a plain user → 403 `wallet_requires_agent`) → 200 `AccessView` or quote; refusals 402 `{error, detail}` as `/purchases`. Audit `wallet.access.buy` (params: adapter, amount, access id; never the token).
  - `GET /api/v1/wallet/access?adapter=` — accesses the caller can use or manage (`AccessView` list; recipients get `is_manager=false`) (`wallet.access.read`).
  - `GET /api/v1/wallet/access/{access_id}` — same visibility, else 404 (`wallet.access.read`).
  - `PUT /api/v1/wallet/access/{access_id}/sharing` `{sharing: ["self"|"group:<id>"|"everyone", …]}` — an agent credential acting for the Funding User, or the Funding User via `require_human_credential`; refusals 403 with the `Refusal` code (`wallet.access.share`).
  - `POST /api/v1/wallet/access/tools/{tool}/call` `{arguments, access_id?}` with optional header `X-Agnes-Transport: mcp|agent_runtime|cli` (anything else → `rest`) → 200 `{ok, access_id, usage_id, result, truncated}` or 4xx/502 `{error}` (403 denials, 404 `no_purchased_access`/`access_tool_unknown`, 422 `invalid_arguments`, 502 upstream codes, 504 `timeout`). Any authenticated caller; authorization is the executor's. Audit `wallet.access.call` (tool, access id, outcome).
  - `GET /api/v1/wallet/access/{access_id}/usage?since&group_by=user|agent|group|tool` — managers and finance (`wallet.access.usage.read`).
  - Agent PAT allowlist additions (exact method + path template): `POST /api/v1/wallet/access`, `GET /api/v1/wallet/access`, `GET /api/v1/wallet/access/{access_id}`, `PUT /api/v1/wallet/access/{access_id}/sharing`, `POST /api/v1/wallet/access/tools/{tool}/call`.
  - CLI: `agnes wallet access buy --adapter apify --usd 1 --purpose … [--share self|group:<id>|everyone …] [--renew <id>] [--idempotency-key] [--quote] [--json]`, `agnes wallet access list|show <id>|share <id> --share …|usage <id>|call <tool> --args '<json>' [--access <id>]`.
- [ ] **Step 1: Write the failing tests:** `test_buy_requires_agent_and_switch`, `test_buy_response_never_contains_token`, `test_list_shows_shared_and_owned_only`, `test_share_by_agent_for_funding_user`, `test_agent_pat_of_owner_cannot_manage_other_funding_users_access`, `test_share_by_recipient_forbidden`, `test_call_route_maps_executor_codes_to_status`, `test_call_works_with_wallet_switch_off`, `test_agent_pat_allowlist_is_exact` (sibling paths refused), `test_duckdb_backend_501`, CLI: `test_cli_access_buy_and_share`, `test_cli_access_call_prints_error_code_and_exits_nonzero`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_api.py tests/test_cli_wallet.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py tests/test_cli_api_parity.py tests/test_route_auth_guard.py tests/test_api_docs_coverage.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access API and CLI`.

### Task 10: Agent tools on every runtime

Depends on: Task 9.

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (`wallet_buy_access`, `wallet_access_list`, `wallet_access_share`, and one tool per `AdapterTool` generated from `ADAPTERS`), `FOUNDATION_TOOL_NAMES`, `MCP_TOOL_POSTURE`, the wallet `feature_hidden_tool_names` family (`wallet_buy_access` hidden with the switch off; adapter tools and list/share always listed), `app/chat/runner.py` (`_wallet_mcp_server` gets the same tools, calling `_wallet_request`; `_mandate_authorized_tool` covers `wallet_buy_access` only; adapter tools go through the normal approval gate with `apify_call_actor` treated as non-read-only), triple-surface `_COHORT`
- Test: `tests/test_mcp_wallet_agent_tools.py`, `tests/test_runner_wallet_tools.py`, `tests/db_pg/test_wallet_access_transports_pg.py`

**Interfaces:**
- Consumes: the routes of Task 9 (via `_wallet_call` in foundation tools with `X-Agnes-Transport: mcp`, `_wallet_request` in the runner with `agent_runtime`).
- Produces: tools `wallet_buy_access(adapter, amount_usd, purpose, sharing=None, renew_access_id="", idempotency_key="", quote_only=False)` (mints and returns a key when empty), `wallet_access_list(adapter="")`, `wallet_access_share(access_id, sharing)`, `apify_search_actors(search="", limit=10, access_id="")`, `apify_fetch_actor_details(actor, access_id="")`, `apify_call_actor(actor, input=None, access_id="")`, `apify_get_dataset_items(datasetId, limit=100, offset=0, access_id="")` — descriptions and schemas taken from the adapter (plus `access_id`), annotations from `mutating` only (`read_only=not mutating`, `open_world=True`), results returned as JSON text, errors as `{error}`; they never raise. `wallet_buy_access`'s description says the token is never shown, sharing is the agent's decision within its user's reach, and renewal is a new purchase.
- [ ] **Step 1: Write the failing tests:** `test_foundation_adapter_tools_match_adapter_registry`, `test_adapter_tools_never_use_upstream_descriptions`, `test_runner_registers_access_tools`, `test_buy_access_runs_ungated_and_adapter_tools_gated_by_annotation`, `test_bought_access_callable_without_reregistration` (two `create_app()` instances sharing one Postgres database; the second app's Streamable transport started before the purchase made through the first; a recipient's agent calls `apify_search_actors` on the second → ok, usage row with `transport="mcp"`), `test_sse_and_streamable_hit_same_executor`.
- [ ] **Step 2:** Run `pytest tests/test_mcp_wallet_agent_tools.py tests/test_runner_wallet_tools.py tests/db_pg/test_wallet_access_transports_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access tools for agents`.

### Task 11: Finance surface

Depends on: Task 5, Task 7, Task 9.

**Files:**
- Modify: `app/api/wallet_finance.py` (or a new `app/api/admin_wallet_access.py` if that file passes 600 lines), `cli/commands/admin_wallet.py`, `app/api/mcp/foundation_tools.py` (`wallet_access_usage`, read-only, WALLET grant), `src/wallet/notices.py` (`render` for `access.provisioning_failed`, `access.expiring`, `access.low_balance`, `access.expired`), audit/posture/triple-surface/smoke/api-reference
- Test: `tests/db_pg/test_wallet_access_finance_pg.py`, `tests/test_cli_admin_wallet.py`, `tests/wallet/test_notice_render.py`

**Interfaces:**
- Produces (finance gate; not gated by the `wallet` switch):
  - `GET /api/admin/wallet/access?status&adapter&funding_user_id` → `AccessView` list plus `usage: {calls, ok, denied, upstream_error, timeout, cancelled, unknown}` per access (`wallet.access.admin.read`).
  - `GET /api/admin/wallet/access/usage?since&until&group_by=user|agent|group|access|tool&format=json|csv` (`wallet.access.admin.read`); CSV columns: key, label, calls and one column per outcome; the `group` view carries a header note that groups overlap.
  - `POST /api/admin/wallet/access/{id}/revoke` `{reason}`, `PUT /api/admin/wallet/access/{id}/sharing` (narrow + lock), `DELETE /api/admin/wallet/access/{id}/sharing-lock`, `POST /api/admin/wallet/access/{id}/reprovision`, `POST /api/admin/wallet/access/{id}/test` `{tool, arguments}` (runs `execute` with `transport="admin_test"` under the finance user's own authority, so it is refused unless the access is shared with them) — `require_human_credential` + finance; audits `wallet.access.revoke`, `wallet.access.narrow`, `wallet.access.unlock`, `wallet.access.reprovision`, `wallet.access.test`.
  - CLI `agnes admin wallet access list|usage [--group-by] [--csv]|revoke <id> --reason|narrow <id> --share …|unlock <id>|reprovision <id>|test <id> <tool> --args`.
- [ ] **Step 1: Write the failing tests:** `test_finance_list_shows_usage_and_balance_status`, `test_usage_csv_group_overlap_note`, `test_revoke_stops_next_call_and_is_sticky`, `test_narrow_locks`, `test_reprovision_route`, `test_admin_test_goes_through_executor`, `test_non_finance_forbidden`, `test_agent_credentials_cannot_use_finance_routes`, `test_notice_texts_name_access_without_token`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_finance_pg.py tests/test_cli_admin_wallet.py tests/wallet/test_notice_render.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus the audit/triple-surface/parity guards of Task 9 → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance view and controls for purchased access`.

### Task 12: Reconciler for expiry, usage, balance and recovery

Depends on: Task 2, Task 4, Task 7.

**Files:**
- Create: `src/wallet/access_reconcile.py`
- Modify: `app/worker/kinds_wallet_reconcile.py` (calls `reconcile_access(now)` after `reconcile_once`, each isolated so one failure does not skip the other)
- Test: `tests/db_pg/test_wallet_access_reconcile_pg.py`

**Interfaces:**
- Produces `reconcile_access(now: datetime, balance_fetch: Callable[[str, str], tuple[int, bytes]] = pinned_get) -> AccessReconcileReport(expired, notices, balances, stale_usage, recovery_purged)`:
  1. `expire_due(now)` → disable each MCP source, notice `access.expired` to the Funding User.
  2. `expiring_between(now, now + access_expiry_notice_hours)` → notice `access.expiring` (dedupe key per access and credential).
  3. `mark_stale_usage_unknown(now - access_call_timeout_seconds - access_usage_unknown_after_seconds)`.
  4. Active credentials whose `balance_observed_at` is older than `access_balance_poll_minutes`: `pinned_get(adapter.balance_url, token, …)` → `parse_balance` → `record_balance` (failure or `None` → `unknown`); below `access_low_balance_usd` → notice `access.low_balance` to the Funding User and finance, once per credential per UTC day.
  5. `recovery_due(now)` → delete the vault recovery rows past retention, `clear_recovery`.
  6. Vault rows of credentials `superseded` or `failed` whose `expires_at` passed are deleted.
- [ ] **Step 1: Write the failing tests:** `test_expired_access_disabled_and_notified`, `test_expiry_notice_once`, `test_stale_usage_becomes_unknown`, `test_balance_failure_is_unknown_not_zero`, `test_low_balance_notice_once_per_day`, `test_recovery_purged_after_retention`, `test_superseded_credential_deleted_after_its_expiry`, `test_access_reconcile_failure_does_not_block_wallet_reconcile`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_reconcile_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `tests/db_pg/test_wallet_reconcile_pg.py tests/test_audit_nonhttp_posture.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconcile purchased access expiry, usage and balance`.

### Task 13: Access tab on the finance page

Depends on: Task 11.

**Files:**
- Create: `web/src/features/wallet/AccessTab.tsx`
- Modify: `web/src/features/wallet/WalletTabs.tsx`, `web/src/routes/wallet.tsx` as needed, `web/src/features/wallet/wallet.test.tsx`
- Test: `web/src/features/wallet/wallet.test.tsx`

**Interfaces:**
- Consumes: the finance routes of Task 11, typed from `web/src/api/schema.d.ts`.
- Produces: an "Access" tab: table of Purchased Access (adapter, buying agent, Funding User, status, expires, balance with "unknown" shown as such and its observation time, sharing with a lock badge, calls by outcome), usage view with group-by switch and CSV link, actions Revoke (confirmation, reason), Narrow (group picker limited to current sharing), Unlock, Reprovision (only for `provisioning_failed`). `web/src/patterns/` archetypes and `--ds-*` tokens only.
- [ ] **Step 1: Write the failing tests:** `renders accesses with unknown balance`, `revoke asks for confirmation and reason`, `reprovision only for provisioning_failed`, `group usage shows the overlap note`.
- [ ] **Step 2:** Run `pnpm --dir web test -- wallet` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): access tab on the wallet page`.

### Task 14: Documentation and release hygiene

Depends on: Tasks 1–13.

**Files:**
- Create: `changelog.d/wallet-purchased-access.md` (`### Added`, experimental, behind the `wallet` switch)
- Modify: `app/user_docs/agent-wallet.md` (`requires: wallet`), `docs/on-prem-deployment.md` Appendix A (rows for `agi.apify.com` and `mcp.apify.com`: contacted from the API server only when an agent buys or calls Apify access), `docs/api-reference.md`, `CONTRIBUTING.md` (sync-map row: "adding an Access Adapter changes the adapter registry, its foundation and runtime tools and their docs together"), `docs/superpowers/specs/2026-10-03-wallet-shared-access-design.md` status line

- [ ] **Step 1:** User page sections: buying access (Base mainnet only, 1 USD minimum, whole dollars, 14 days, non-refundable), sharing and its reach rule (including "leaving a group ends that share"), calling Apify tools and `access_id`, what finance sees and can do, renewal as a new purchase and that older runs are not reachable, the honest limit of credential scrubbing. Name pages by path.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` and `pytest tests/test_user_docs.py tests/test_changelog_integrity.py tests/test_document_links.py tests/test_api_docs_coverage.py -q` → PASS.
- [ ] **Step 3:** `source .venv/bin/activate`; `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q` → PASS (the `fast` lane runs once before the push, by whoever pushes).
- [ ] **Step 4:** Commit `docs(wallet): purchased access user guide, on-prem egress, changelog`.

### Task 15: Mainnet acceptance (manual, with Petr)

Run on the dev instance with a `base` wallet holding a few USD; record results in the PR.

- [ ] Before building Task 1, re-read `https://agi.apify.com/` and `https://docs.apify.com/integrations/x402.md`; if a pinned fact differs (URLs, `token`/`expiresAt`/`remainingBalanceUsd`, the balance response shape, the four tool names and their input properties on `mcp.apify.com` `tools/list`), fix the adapter and the spec first.
- [ ] An agent with a 2 USD mandate buys 1 USD of Apify access with sharing `self`; the chat transcript, the purchase row, audit records and logs contain no token; the purchase settles on Base.
- [ ] The agent calls `apify_search_actors`; a colleague's agent cannot until the buying agent shares with a group both belong to; then it can, in the same session, through the kai engine; usage shows both callers.
- [ ] Finance narrows to `self` and locks; the agent's widening is refused `sharing_locked`; finance revokes; the next call is refused `access_revoked`.
- [ ] A balance appears on the finance page; with the balance endpoint blocked it shows `unknown`.

## Rulings on the 2026-10-03 design review

Every review point is a task above or one of these rulings (decided here, recorded in the amended spec and ADR-0011):

1. **Credential containment before persistence** — Task 3 (purchase kind fixed at reservation, capture before `record_send`, metadata-only rows, encrypted recovery copy, idempotency bound to kind/adapter/amount/renewal target, unpaid and quote paths covered, `paid_fetch` blocked from adapter purchase URLs and access keys).
2. **Recovery copy access** — no person reads it in release one; admins can only re-run provisioning (Task 7, 11); retention 15 days (Task 12).
3. **Redaction limits** — typed public errors, metadata-only logs, scrubbing of every generation's token in results and errors (Task 4, 8); the residual risk of a merchant encoding its own credential is documented, not denied (Task 14).
4. **Payment does not authorize a destination** — adapter-pinned endpoints only; HTTPS, public address checked at connect time, connection pinned to the checked address, no redirects, every request (including SSE endpoint discovery) on the pinned origin, independent of the instance's MCP URL switches (Task 4). Cross-origin relationships (purchase on `agi.apify.com`, MCP on `mcp.apify.com`) come only from adapter code. Paying any merchant per call stays open (ADR-0003).
5. **Ownership** — owner pair `(buying_agent_id, funding_user_id)`; managers exactly as in the spec; an owner-bound agent PAT cannot manage another Funding User's access (Task 5, 9). Recipients only call. Leaving a group ends the share at the next call (reach checked per call, no reconciler needed); an inactive Funding User disables the access. Everyone is permitted. Finance revocation is sticky (Task 2, 5).
6. **Deny-by-default grants** — sharing lives in `purchased_access` and `purchased_access_groups`, not in `resource_grants` or `tool_grants`; generic MCP visibility never includes purchased sources, so removing the last group cannot reopen anything; `self` is the owner pair, always implicit (Task 5, 6). Source and tool grants are not used, so there is nothing to change non-atomically.
7. **Merchant tools and instructions** — namespaced (`apify_*`), bounded, descriptions and schemas pinned in the adapter, provenance stated in descriptions, `readOnlyHint` ignored, mutating tools declared by the adapter (`apify_call_actor`), arguments validated against the pinned schema, results size-capped (Task 1, 8, 10). Admin routes cannot bypass the invariants (Task 6).
8. **Own record linked to `mcp_sources`** — Task 2 (`purchased_access`, `access_credentials`) with the link held on the access side because `mcp_sources` is a frozen pair.
9. **Exact credential resolution failing closed** — Task 4 (`PurchasedSourceRequiresExecutor`; pinned sessions never consult the generic chain).
10. **Live tool registration across replicas** — adapter tools are code registered at startup on every replica and transport; purchases add rows, never tools; acceptance test across two app instances (Task 10).
11. **One shared executor** — every surface (native runtime, both MCP transports through foundation tools, CLI, REST, admin test) reaches `POST /api/v1/wallet/access/tools/{tool}/call` and `execute` (Task 8, 9, 10, 11). Materialization is not offered for purchased sources (Task 6).
12. **Usage ledger before dispatch** — Task 8 (contents, outcomes, no arguments or bodies, overlapping groups as a list) and Task 12 (`unknown` recovery). Balance observations separate from call counts (Task 2, 12).
13. **Expiry and revocation at every dispatch** — Task 5 `authorize_call`, Task 8 test; settlement, provisioning and usability are separate states (Task 2, 7).
14. **Renewal** — a new mandated purchase by a manager, serialized by a partial unique index, new generation activated atomically after validation, never undoing a revocation; old generations kept until their expiry but not reachable through tools in release one (Task 7, 12).
15. **Balance** — returned `expiresAt` and timestamped observations; polling failure is `unknown`, never zero (Task 7, 12).
16. **Release-one cut** — exactly the spec's *Release one*; everything in *Out of scope* is deferred.
17. **Calling while the `wallet` switch is off or the wallet is frozen** — allowed until expiry or revocation (already paid); buying is refused (Task 9).
18. **ADR numbering** — the decision record is ADR-0011 (0006 is taken on `main`).

## Parallel build

- Wave 1: Task 1, Task 2.
- Wave 2: Task 3, Task 4, Task 5.
- Wave 3: Task 6, Task 7, Task 8.
- Wave 4: Task 9, Task 12.
- Wave 5: Task 10, Task 11.
- Wave 6: Task 13; then Task 14; Task 15 with Petr.
- Only Task 2 writes a migration. `app/main.py`, `src/audit_posture.py`, `src/audit_events.py`, the triple-surface map, smoke `COVERED_ROUTES`, `docs/api-reference.md` and the OpenAPI snapshot are merge magnets touched by Tasks 9 and 11: the integrator applies 9 before 11.
