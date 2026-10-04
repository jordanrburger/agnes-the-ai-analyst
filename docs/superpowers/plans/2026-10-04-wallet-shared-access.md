# Wallet Shared Purchased Access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An agent buys prepaid access from Apify under its Spending Mandate without ever seeing the token, shares it within its Funding User's reach, and every agent and person it is shared with can call Apify's tools through Agnes, with usage, expiry, revocation and balance visible to finance.

**Architecture:** A reviewed Access Adapter (`apify`) pins the purchase URL, credential location, MCP endpoint (with an explicit tool selection), balance endpoint and a bounded tool set. Before any money moves, Agnes records a pending credential operation that holds the access's single provisioning slot; the Wallet Purchase is reserved with a link to that operation and kind `access`, and its response is projected to typed metadata, with the raw body kept only as an encrypted recovery copy. Provisioning extracts the token into the vault and activates it through a fenced, generation-checked transition; a reconciler resumes every interrupted step. Postgres-only records own the commercial facts; an `mcp_sources` row is the deny-by-default execution and connection-scope projection, outside every generic MCP path. One resolver turns any authenticated request into an access caller (acting agent, Funding User, human credential, session); the adapter's tools are code on every runtime and all reach one REST route whose executor authorizes, revalidates right before `tools/call`, connects only to the pinned public HTTPS origin with receive-time limits and log containment, scrubs the result and records usage before and after dispatch.

**Tech Stack:** FastAPI, SQLAlchemy 2 + Alembic (Postgres only), the MCP Python SDK 1.29 client (`streamablehttp_client(httpx_client_factory=…)`), `src/net/ssrf_safe_client.py`, `jsonschema`, Python `logging` filters with `contextvars`, Typer CLI, worker `JobKind`, React SPA (`web/`).

**Spec:** `docs/superpowers/specs/2026-10-03-wallet-shared-access-design.md` (decision: `docs/adr/0011-purchased-access-as-mcp-source.md`; builds on ADR-0002–0005 and `docs/superpowers/plans/2026-10-02-agent-wallet-mvp.md`). Review resolutions: `plan-resolution.md` in the planning scratchpad, summarized in *Rulings* at the end.

## Global Constraints

- Postgres-only app-state: models in `src/models/wallet_access.py`, one Alembic revision `0188_wallet_purchased_access` (`down_revision = "0187_artifact_form_responses"`; re-check the head on `origin/main` before writing it and take the next free number), appended to `migrations/shipped_revision_ids.txt`; repo `src/repositories/wallet_access_pg.py` registered PG-only as `"wallet_access"`, reached only via `wallet_access_repo()`. Every new route answers the typed `501 requires_postgres_backend` on DuckDB and is listed in `_PG_ONLY_ROUTE_EXEMPTIONS` of `tests/db_pg/test_get_status_parity_sweep.py` / `test_mutation_status_parity_sweep.py` when parameter-free. `mcp_sources` and `tool_registry` (frozen DuckDB↔PG pairs) get no schema change, and ordinary MCP on a DuckDB instance must behave exactly as before.
- No comments in added code. Why goes in the PR description.
- Money is `int` USDC atomic units below the API boundary, USD decimal strings at it, converted only in `src/wallet/units.py`. No `float`.
- Settings: `wallet:` keys read with `get_value("wallet", key, default=...)` inside the function that uses them, declared in `_KNOWN_FIELDS["wallet"]`: `access_call_timeout_seconds` 60, `access_provision_timeout_seconds` 30, `access_max_result_bytes` 1048576, `access_max_receive_bytes` 4194304, `access_rate_limit_per_minute` 30, `access_expiry_notice_hours` 48, `access_low_balance_usd` "0.5", `access_balance_poll_minutes` 60, `access_recovery_retention_days` 15, `access_usage_unknown_after_seconds` 300, `access_operation_lease_seconds` 120. No new environment variable, switch, Terraform or Secret Manager entry.
- Vault rows only: `wallet_access/credential/<credential_id>` (the token) and `wallet_access/recovery/<credential_id>` (JSON `{status, body_b64}`). Read per call through `system_secrets_repo()`. Never logged, never returned by any route, never in an audit record, notice or exception message.
- Every code path that holds a purchased token runs inside `credential_scope(secrets)` (Task 4), which scrubs records of the `mcp`, `httpx`, `httpcore`, `anyio` and `app`/`src`/`connectors` loggers emitted in that context.
- Buying is gated by `require_wallet_spending_enabled()` (the `wallet` switch) and the mandate rules of ADR-0003. Calling, listing and finance are not gated by the switch.
- Release one ships exactly one adapter, `apify`, on network `base` (Base mainnet). The agent never supplies a URL, JSON pointer, MCP endpoint or balance URL. `paid_fetch` stays open to any merchant.
- Destination rule for every purchased-access connection: `https` only, public address only (`private_networks="refuse"`, independent of `ssrf_allowed_hosts` and of the `mcp.source_url_*` switches), the connection pinned to the resolved address, `follow_redirects=False`, `Accept-Encoding: identity` with any other `Content-Encoding` refused, every request's origin equal to the adapter's pinned origin, and at most `access_max_receive_bytes` received per response stream.
- Identity: every new route resolves its caller once through `resolve_wallet_caller` (Task 6). Owner pair `(buying_agent_id, funding_user_id)`; managers are only that agent acting for that Funding User, or that Funding User with a human credential. Finance is `require_human_credential` + `require_resource_access(ResourceType.WALLET, "default")` (admins pass), under `/api/v1/wallet/finance/…` like the existing finance routes, never `/api/admin/…`, and no verb segment in any path (`tests/test_api_design_rules.py`).
- Every new route has a Pydantic `response_model` (`tests/test_api_response_typing_ratchet.py`), declares audit posture in `src/audit_posture.py` with actions in `src/audit_events.py` `CATALOG`, appears in the triple-surface map exactly as in Task 12's table, in smoke `COVERED_ROUTES` (`tests/db_pg/test_endpoints_smoke.py`), `docs/api-reference.md`, `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`).
- New tables carry no foreign keys to `users`, `agents`, groups or chat sessions (history survives deletions), matching ADR-0004.
- Glossary words only: Access Adapter, Purchased Access, Access Usage, Merchant (never "vendor"), Funding User, Wallet Purchase, Spending Mandate.
- Tests use `shared_app` / `seeded_app`; anything touching Postgres lives under `tests/db_pg/`. Network fakes reach the code only through the `inner` transport seam of Task 4. Executors run `--lane impacted` only; the single `fast` lane runs once before the push.

## Review Focus

1. **Replay leakage:** a `paid_fetch` (REST, MCP, native tool, CLI) that reuses an access purchase's idempotency key even with an identical fingerprint, or targets the adapter's purchase URL path or a sub-path, never returns the token. Task 3 `test_paid_fetch_never_replays_access_purchase`, `test_paid_fetch_to_adapter_purchase_url_refused`.
2. **Endpoint substitution and leaky logs:** a redirect, an SSE `endpoint` on another origin, a second DNS answer pointing at a private address, or SDK DEBUG/WARNING logging of session ids and init results never carries or prints the bearer. Task 4 `test_pinned_transport_refuses_cross_origin_and_redirect`, `test_dns_rebinding_to_private_address_refused`, `test_sdk_logs_are_scrubbed_inside_credential_scope`.
3. **Cross-human use:** one shared agent serves users A and B; acting for B it can neither call, discover, auto-select nor manage A's unshared access, through REST, native runtime and both MCP transports. Task 6 `test_shared_agent_for_other_user_is_not_owner_pair`, Task 12 `test_cross_human_call_and_discovery_on_every_surface`.
4. **Money-safe renewal and crash recovery:** two renewals with different keys and mandates dispatch exactly one payment authorization; a crash at any persistence boundary ends in an active credential or a visible `provisioning_failed`, never an orphaned paid token or a second payment. Task 9 `test_concurrent_renewals_one_payment`, Task 9 `test_expired_lease_holder_cannot_pay`, Task 9 `test_crash_at_every_boundary_recovers`, Task 8 `test_recovery_transition_table`, Task 15 `test_reconciler_resumes_pending_operations`.
5. **Narrowing never reopens, and revocation wins mid-call:** finance narrow+lock racing an agent widen never leaves a wider locked set; removing the last group or the Funding User leaving a group leaves only the owner pair; a revoke or expiry during session initialization stops the `tools/call`. Task 2 `test_finance_narrow_lock_races_agent_widen`, Task 7 `test_purchased_source_never_visible_through_generic_grants`, Task 11 `test_revalidated_right_before_tools_call`.

---

### Task 0: Merchant contract verification (before any code, with Petr)

**Files:**
- Create: `tests/wallet/fixtures/apify/purchase_response.json`, `tests/wallet/fixtures/apify/tools_list.json`, `tests/wallet/fixtures/apify/balance_response.json` (token values replaced by `"<token>"`)
- Modify: the spec's *Problem* paragraph if any fact differs

- [ ] **Step 1:** Re-read `https://agi.apify.com/`, `https://docs.apify.com/integrations/x402.md` and the Apify MCP server README (tools configuration). Confirm or correct: purchase URL and `amount`/`currency` parameters, whole-dollar rule, minimum, response fields `token`/`remainingBalanceUsd`/`expiresAt`, network `base`, balance URL `https://agi.apify.com/prepaid-tokens/balance` and its JSON response field, and the hosted-server tool-selection syntax.
- [ ] **Step 2:** Petr buys one 1 USD token outside the access feature (any x402 client or `agnes wallet buy` on the dev instance; the token is used only for this check and then left to expire). With it: save the purchase response, the balance response, and `tools/list` of the pinned endpoint `https://mcp.apify.com/?tools=search-actors,fetch-actor-details,call-actor,get-dataset-items` (or the selection syntax Step 1 found). Redact the token in all three files.
- [ ] **Step 3:** Verify replay semantics with the same token purchase: re-send the original request with the already-used payment header and record whether Apify returns the same `token` (idempotent replay), a fresh one, or an error. The answer sets `AccessAdapter.settled_replay` in Task 1 (`True` only for "same token"); without it a settled purchase whose response was never captured ends `delivery_unrecoverable`.
- [ ] **Step 4:** Record the pinned endpoint string, the four upstream names and their input property names in the PR description; Task 1 copies them verbatim. Any difference from this plan's Task 1 values is fixed in Task 1's interface before it starts.
- [ ] **Step 5:** Commit `test(wallet): captured Apify access contract fixtures`.

### Task 1: Glossary, settings, refusals, notices and the Apify adapter (pure)

Depends on: Task 0.

**Files:**
- Create: `src/wallet/access_adapters.py`
- Modify: `GLOSSARY.md` (`## Agent Wallet` area), `src/wallet/refusals.py`, `src/wallet/notices.py` (`render` for the access kinds), `app/api/admin.py` (`_KNOWN_FIELDS["wallet"]`), `config/instance.yaml.example` (`wallet:` keys)
- Test: `tests/wallet/test_access_adapters.py`, `tests/wallet/test_notice_render.py`, `tests/test_wallet_switch.py`

**Interfaces:**
- Produces:
  - `Refusal` members: `access_adapter_unknown`, `access_network_unavailable`, `access_not_offered`, `use_buy_access`, `access_provisioning_failed`, `renewal_in_flight`, `access_revoked`, `access_not_found`, `not_access_manager`, `sharing_beyond_reach`, `sharing_locked`, `finance_can_only_narrow`, `invalid_access_amount`, `caller_unresolved`, `access_operation_lost`.
  - `AdapterTool(exposed_name, upstream_name, description, input_schema: dict, mutating: bool)`, `ExtractedCredential(token: str, expires_at: datetime, balance_atomic: int | None)`, `AccessExtractionFailed(Exception)` with `reason: str` from a closed set (`not_json`, `token_missing`, `token_invalid`, `expired`, `too_large`) — never body text.
  - `AccessAdapter(key, display_name, network_key, purchase_base_url, mcp_endpoint, balance_url, min_amount_atomic, max_lifetime: timedelta, max_response_bytes, settled_replay: bool, tools: tuple[AdapterTool, ...])` with `purchase_url(amount_atomic: int) -> str`, `extract(status: int, body: bytes, purchased_at: datetime, now: datetime) -> ExtractedCredential`, `parse_balance(body: bytes) -> int | None`.
  - `ADAPTERS: Mapping[str, AccessAdapter]`, `adapter_for(key) -> AccessAdapter` (unknown → `WalletRefused(access_adapter_unknown)`), `adapter_tool(exposed_name) -> tuple[AccessAdapter, AdapterTool] | None`, `is_adapter_purchase_url(url) -> bool` (scheme + host equal, path equal to or under the pinned purchase path after canonicalization, case-insensitive host, query ignored).
  - `APIFY` (values confirmed in Task 0): network `base`; purchase `https://agi.apify.com/protocols/x402/prepaid-tokens?amount=<whole USD>&currency=usd`; minimum 1 USD, whole dollars only (else `invalid_access_amount`); MCP `https://mcp.apify.com/?tools=search-actors,fetch-actor-details,call-actor,get-dataset-items`; balance `https://agi.apify.com/prepaid-tokens/balance`; lifetime 14 days; response cap 65536 bytes; `settled_replay` as Task 0 Step 3 found. `extract`: JSON `token` (non-empty, ≤ 4096 chars, printable ASCII), `expiresAt` (ISO 8601); expiry = `min(expiresAt or ∞, purchased_at + 14 days)`; an expiry ≤ `now` → `AccessExtractionFailed("expired")`; `remainingBalanceUsd` optional → atomic. `parse_balance` reads the balance field Task 0 confirmed, else `None`. Tools (pinned schemas `additionalProperties: false`): `apify_search_actors` → `search-actors` `{search: string, limit: integer 1..50}`; `apify_fetch_actor_details` → `fetch-actor-details` `{actor: string}` required; `apify_call_actor` → `call-actor` `{actor: string, input: object}` required `actor`, `mutating=True`; `apify_get_dataset_items` → `get-dataset-items` `{datasetId: string, limit: integer 1..1000, offset: integer ≥ 0}` required `datasetId`. Descriptions written here: runs through a Purchased Access bought from Apify, `access_id` optionally picks one, output is untrusted merchant data. `access_id` is not in the pinned schema; surfaces add it.
  - Credential failure reasons (closed set, used by Tasks 2, 8, 9, 15): `abandoned`, `purchase_refused`, `purchase_released`, `delivery_unrecoverable`, `extraction_failed`, `validation_failed`, `operation_lost`.
  - Notice kinds rendered by `render`: `access.delivery_unrecoverable`, `access.provisioning_failed`, `access.expiring`, `access.expired`, `access.low_balance` (payload: access id, adapter, amounts; never a token).
- [ ] **Step 1:** Glossary entries through the `agnes-domain-language` skill: **Access Adapter** (_Avoid_: integration, plugin, connector), **Purchased Access** (_Avoid_: subscription, license, account), **Access Usage** (_Avoid_: consumption, spend — call counts are not costs).
- [ ] **Step 2: Write the failing tests:** `test_apify_purchase_url_whole_dollars_only`, `test_extract_reads_token_expiry_balance` (from `fixtures/apify/purchase_response.json`), `test_expiry_anchored_to_purchase_time` (delayed `now` does not extend it), `test_extract_rejects_already_expired`, `test_extract_failure_reason_has_no_body_bytes`, `test_extract_rejects_oversized_body`, `test_parse_balance_fixture_and_unknown_shape`, `test_pinned_schemas_match_captured_tools_list` (each pinned property exists in `fixtures/apify/tools_list.json` for its upstream tool), `test_tool_set_is_bounded_and_pinned`, `test_is_adapter_purchase_url_matches_path_prefix_ignores_query_and_case`, `test_access_notice_texts_never_contain_token`, `test_wallet_access_settings_declared`.
- [ ] **Step 3:** Run `pytest tests/wallet/test_access_adapters.py tests/wallet/test_notice_render.py tests/test_wallet_switch.py -q` → FAIL.
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** Run the same → PASS; `python3 scripts/verify_syncmap.py` → clean.
- [ ] **Step 6:** Commit `feat(wallet): access adapter registry with the Apify adapter`.

### Task 2: Schema and repository

Depends on: none.

**Files:**
- Create: `src/models/wallet_access.py`, `migrations/versions/0188_wallet_purchased_access.py`, `src/repositories/wallet_access_pg.py`
- Modify: `src/models/wallet.py` (`WalletPurchase.kind`, `access_credential_id`, `response_size`), `src/models/__init__.py`, `src/repositories/__init__.py`, `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_wallet_access_pg.py`

**Interfaces:**
- Produces schema (text uuid `id` PK, `created_at`/`updated_at` timestamptz, named check constraints):
  - `wallet_purchases`: `kind` (`fetch|access`, default `fetch`), `access_credential_id` nullable unique, `response_size` bigint nullable.
  - `purchased_access`: `adapter`, `buying_agent_id`, `funding_user_id`, `mcp_source_id` unique not null (deterministic `purchased-<access_id>`, written when the access opens, before any projection exists), `projection_enabled` bool, `status` (`provisioning|active|provisioning_failed|expired|revoked`), `share_everyone` bool, `sharing_locked_by`/`sharing_locked_at` nullable, `revoked_by`/`revoked_at`/`revoked_reason` nullable, `expires_at` nullable.
  - `purchased_access_groups`: PK `(access_id, group_id)`, `added_by`, `added_at`.
  - `access_credentials`: `access_id`, `generation` int, `funding_user_id`, `idempotency_key`, `fingerprint`, `amount_atomic`, `status` (`pending|active|superseded|failed`), `operation_token` (uuid, fencing value, rotated on every claim), `operation_expires_at`, `failure_reason` nullable (Task 1 closed set), `expires_at` nullable, `cleanup_after` not null, `activated_at` nullable, `balance_atomic` nullable, `balance_status` (`ok|unknown`) nullable, `balance_observed_at` nullable, `recovery_status` int nullable (HTTP status of the kept recovery copy), `recovery_expires_at` nullable, `credential_stored` bool, `projection_done` bool, `scrub_until` nullable. Unique `(access_id, generation)`; unique `(funding_user_id, idempotency_key)`; partial unique `(access_id)` where `status='active'`; partial unique `(access_id)` where `status='pending'`.
  - `access_usage`: `access_id`, `credential_id`, `purchase_id`, `mcp_source_id`, `tool`, `caller_user_id`, `agent_id`, `funding_user_id`, `session_id`, `turn_id` (nullable), `credential_kind` (`person_session|person_pat|agent_session|agent_pat|mcp_bridge|admin_test`, server-derived), `reported_transport` (self-reported, nullable), `authorization_basis` jsonb (`{"kind": "owner"|"groups"|"everyone", "group_ids": [...]}`), `state` (`started|finished`), `outcome` nullable (`ok|denied|upstream_error|timeout|cancelled|unknown`), `error_code` nullable, `started_at`, `finished_at`, `latency_ms`. Indexes `(access_id, started_at)`, `(state, started_at)`, `(caller_user_id, started_at)`, `(agent_id, started_at)`.
- Produces repo methods (`WalletAccessPgRepository`), every state change a conditional update under a `SELECT … FOR UPDATE` of the `purchased_access` row:
  - `open_operation(*, adapter, buying_agent_id, funding_user_id, idempotency_key, fingerprint, amount_atomic, share_everyone, group_ids, renew_access_id, lease_s, lifetime) -> tuple[dict, bool]` — one transaction. Existing `(funding_user_id, idempotency_key)`: returns it (`created=False`) when the fingerprint matches, else raises `OperationConflict`. New access: inserts `purchased_access` (`provisioning`, groups) and a `pending` generation 1. Renewal: locks the access, refuses `revoked` (`AccessRevokedError`), inserts the next generation `pending` (the pending partial unique → `RenewalInFlight`). Sets `operation_token`, `operation_expires_at = now + lease_s`, `cleanup_after = now + lifetime + 1 day`, and for a new access `mcp_source_id = f"purchased-{access_id}"`.
  - Lease rules: the holder of the current `operation_token` extends the lease with `renew_lease(credential_id, token, lease_s) -> bool` (conditional on the token and an unexpired lease); `reserve_purchase` and `mark_signed` extend it too (Task 3). `claim_operation(credential_id, *, from_statuses: set[str]) -> str | None` rotates the token only when the lease has expired, or when the credential is `failed` (reprovision, subject to the pending unique); a same-key retry or poll never claims a live lease. It returns `None` when the lease is live, another generation holds the slot, or the access is revoked.
  - `store_recovery(credential_id, operation_token, status, body) -> bool` — one transaction holding the `purchased_access` row lock: refused when the token is not current or the credential is not `pending`; writes the vault row through `system_secrets_repo().upsert(name, value, conn=conn)` only when no copy exists, or the kept one is not 2xx and this one is; updates `recovery_status` and `recovery_expires_at` in the same transaction.
  - `store_credential(credential_id, operation_token, token_value) -> bool` — same lock and fence; writes `wallet_access/credential/<credential_id>` only while `credential_stored` is false (immutable once written).
  - `activate_credential(credential_id, operation_token, expires_at, balance_atomic) -> bool` — succeeds only when the credential is `pending` with that token, the access is not `revoked`, and its generation is greater than the active one's; previous `active` → `superseded` with `scrub_until = now + access_call_timeout_seconds`; access `active`, `expires_at` set.
  - `fail_credential(credential_id, operation_token, reason) -> bool` (same fencing; access `provisioning_failed` only when it has no active generation).
  - `access_lock(access_id)` — context manager yielding a connection that holds the `purchased_access` row lock; `projection_state(access_id, *, conn) -> bool` — `enabled` derived from authoritative state only: access `active`, not revoked, `expires_at > now`, an active credential; `set_projection_enabled(access_id, enabled, *, conn)`.
  - `mark_projection_done(credential_id) -> None`, `clear_recovery(credential_id) -> None`.
  - `apply_sharing(access_id, *, spec_everyone, spec_group_ids, by, actor: Literal["manager","finance"], lock: bool, reach_group_ids: frozenset[str] | None) -> SharingResult` — one transaction under the row lock: revoked → `access_revoked`; manager: a widening (`everyone` false→true, or a group not in current groups while current `everyone` is false) of a locked access → `sharing_locked`, a group outside `reach_group_ids` → `sharing_beyond_reach`; finance: anything not a narrowing → `finance_can_only_narrow` (narrowing: `everyone` true→false or unchanged false, groups ⊆ current groups, or any groups when current `everyone` is true); writes the set and, when `lock`, the lock, atomically.
  - `unlock_sharing(access_id, by)`, `revoke(access_id, by, reason) -> bool`.
  - `get_access(access_id)` (with `group_ids`), `access_for_source(mcp_source_id)`, `purchased_source_ids() -> frozenset[str]`, `list_accesses(*, adapter=None, statuses=None, funding_user_id=None)`, `credential_by_key(funding_user_id, idempotency_key)`, `credential(credential_id)`, `credentials(access_id)`, `active_credential(access_id)`, `scrub_set(access_id, now) -> list[str]` (vault keys of active, pending and superseded-within-`scrub_until` generations).
  - `record_balance(credential_id, balance_atomic: int | None, observed_at)` (`None` → `unknown`, last value kept).
  - Usage: `start_usage(**fields) -> str`, `finish_usage(usage_id, outcome, error_code, finished_at) -> bool` (conditional on `started`), `record_denied(**fields) -> str`, `mark_stale_usage_unknown(older_than) -> int`, `usage_summary(*, access_id=None, since=None, until=None, group_by: Literal["user","agent","group","access","tool"]) -> list[dict]` (per-outcome counts; `group` expands `group_ids`, rows overlap).
  - Reconciler queries: `expire_due(now)`, `expiring_between(start, end)`, `stale_operations(now)` (pending with `operation_expires_at < now`), `cleanup_due(now)` (any credential past `cleanup_after`, and recovery rows past `recovery_expires_at`), `projection_pending()`.
- [ ] **Step 1: Write the failing tests:** `test_open_operation_creates_access_and_pending_generation`, `test_open_operation_same_key_returns_existing`, `test_open_operation_conflicting_fingerprint`, `test_second_renewal_hits_pending_slot_before_any_purchase`, `test_activate_requires_current_token_and_newer_generation` (an older generation completing late does not supersede a newer active one), `test_duplicate_completion_loses`, `test_activate_refused_after_revoke`, `test_fail_after_activation_is_refused` (token rotated by activation), `test_reprovision_claim_respects_pending_slot`, `test_claim_never_steals_live_lease`, `test_renew_lease_requires_current_token`, `test_mcp_source_id_assigned_at_open`, `test_competing_2xx_captures_first_wins` (two threads store 2xx copies; exactly one is kept), `test_delayed_stale_writer_cannot_overwrite` (an old token's `store_recovery` after a re-claim is refused), `test_store_credential_is_immutable`, `test_finance_narrow_lock_races_agent_widen` (two threads with a barrier: final set is never wider than the finance set while locked), `test_manager_may_narrow_while_locked`, `test_narrowing_from_everyone_to_groups`, `test_revoke_is_sticky`, `test_usage_finish_conditional_and_stale_unknown`, `test_usage_summary_group_overlap`, `test_record_balance_unknown_keeps_last_value`, `test_cleanup_due_covers_active_revoked_failed_and_recovery`, `test_purchase_kind_defaults_to_fetch`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_pg.py -q` → FAIL.
- [ ] **Step 3:** Write models, revision (true-inverse downgrade), repo, registration.
- [ ] **Step 4:** Run `pytest tests/db_pg/test_wallet_access_pg.py tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access schema and repository`.

### Task 3: Credential containment in the purchase flow

Depends on: Task 1, Task 2, Task 4 (`credential_scope`, entered by `WalletService` for every access purchase before its first request).

**Files:**
- Modify: `src/wallet/service.py`, `src/wallet/x402.py` (typed settlement projection), `src/repositories/wallet_pg.py` (`reserve_purchase` stores `kind` and `access_credential_id`; `record_send` stores `response_size`; first delivered response kept as today), `app/api/wallet_purchases.py`, `app/api/wallet_finance.py` (`/api/v1/wallet/finance/purchases` views and CSV), `app/api/mcp/foundation_tools.py` (`wallet_purchases` output)
- Test: `tests/db_pg/test_wallet_access_purchase_pg.py`, `tests/db_pg/test_wallet_finance.py`

**Interfaces:**
- Consumes: `is_adapter_purchase_url`, `AccessAdapter` (Task 1); columns of Task 2.
- Produces:
  - `AccessResponseMeta(status: int | None, media_type: str, body_length: int, body_sha256: str | None)` — `media_type` is `application/json`, `text/plain` or `other` (no header text kept); `SettlementMeta(success: bool, tx_hash: str | None, network: str | None)` from `parse_merchant_claim` with `tx_hash` matching `^0x[0-9a-fA-F]{64}$` and `network` one of the known networks, everything else (payer, error text) dropped.
  - `AccessCapture` protocol: `capture(purchase_id: str, status: int | None, body: bytes | None) -> None` — called by `_deliver` for every response of an access purchase **before** `record_send`; writes the recovery copy only when none exists yet or the stored one is not a 2xx and this one is (first successful copy preserved).
  - `PurchaseRequest.kind: Literal["fetch","access"] = "fetch"`, `PurchaseRequest.access_fingerprint: str | None`, `PurchaseRequest.access_credential_id: str | None`, `PurchaseRequest.access_operation_token: str | None` (all three set together for `access`).
  - Operation fence in the money transitions: `reserve_purchase` and `mark_signed` (in `wallet_pg.py`), for an access purchase, also lock the `access_credentials` row (lock order for every writer: wallets → allowances → mandates → merchants → access_credentials → wallet_purchases) and proceed only when it is `pending`, its `operation_token` equals the request's and its lease has not expired, extending the lease in the same transaction; otherwise `reserve_purchase` refuses `access_operation_lost` and `mark_signed` releases the row with that reason, so nothing is signed or sent.
  - `WalletService.redeliver(purchase_id, capture) -> PurchaseOutcome` — for a `signed` access purchase before `valid_before` with no delivered response: re-sends the stored request with the stored authorization (no new reservation or signature), subject to `_resend_halted`. `WalletService.redeliver_settled(purchase_id, capture) -> PurchaseOutcome` — for a `settled` access purchase without a captured 2xx, only when the adapter's `settled_replay` is true: re-sends the stored request and payment header once. Neither ever reserves or signs.
  - `wallet_repo().purchase_for_credential(credential_id) -> dict | None` (by `access_credential_id`).
  - `WalletService.purchase(spender, req, capture=None)` and `_replay(..., capture=None)` — `capture` required iff `kind == "access"`, forwarded on every re-delivery.
  - For `kind="access"`: `record_send(…, response_headers=None, response_body=None, sha, size, claim=asdict(SettlementMeta))`; the outcome has `body=None`, `headers={}` and a `meta: AccessResponseMeta`; a non-402 first response → `access_not_offered` with nothing recorded; quote returns terms only and records nothing. Idempotency uses `access_fingerprint` (sha256 of kind, adapter, amount, renewal target and sorted sharing).
  - `_replay`: a stored row whose `kind` differs from the request's → `idempotency_conflict`, checked **before** the fingerprint comparison.
  - `purchase(kind="fetch")` to a URL with `is_adapter_purchase_url` → `use_buy_access` before any request.
  - Finance views (`/api/v1/wallet/finance/purchases`, CSV, `wallet_purchases` MCP) add `kind`; `access` rows show status, size, sha and settlement tx hash only.
- [ ] **Step 1: Write the failing tests** (fake merchant returning `fixtures/apify/purchase_response.json` with a real-looking token after payment, and echoing the token in `Content-Type`, `PAYMENT-RESPONSE` `errorReason`, `payer` and `transaction`): `test_access_purchase_persists_typed_metadata_only` (no token substring anywhere in the purchase row, including `merchant_claim`), `test_reserve_and_sign_refuse_stale_operation_token`, `test_redeliver_never_signs_or_reserves`, `test_redeliver_settled_only_with_settled_replay`, `test_access_purchase_runs_inside_containment` (an access purchase, a redelivery and a failed extraction leave no token in caplog at DEBUG with `httpcore` tracing on), `test_token_echo_in_headers_and_claim_not_persisted`, `test_extraction_failure_path_persists_nothing_raw`, `test_access_outcome_has_no_body_or_headers`, `test_capture_runs_before_record_send`, `test_first_successful_recovery_copy_preserved`, `test_replay_redelivery_forwards_capture`, `test_paid_fetch_never_replays_access_purchase` (an access row whose `request_sha256` equals the fetch request's fingerprint → `idempotency_conflict`, no body), `test_paid_fetch_to_adapter_purchase_url_refused` (exact path and a sub-path), `test_unpaid_access_response_refused_and_discarded`, `test_access_quote_records_nothing`, `test_access_idempotency_includes_sharing_and_amount`, `test_finance_csv_shows_kind_without_access_body`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_purchase_pg.py tests/db_pg/test_wallet_finance.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `tests/db_pg/test_wallet_service_pg.py tests/db_pg/test_wallet_purchases_api.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): contain access purchase responses before persistence`.

### Task 4: Pinned connection, receive limits, log containment and the fake Apify

Depends on: Task 1 (fixtures and adapter values for the fake).

**Files:**
- Create: `src/wallet/access_network.py`, `tests/wallet/streaming_transport.py` (`StreamingTransport(httpx.AsyncBaseTransport)` returning an `httpx.AsyncByteStream` that yields generated chunks lazily and counts the bytes pulled), `tests/wallet/fake_apify.py` (ASGI app for finite protocol fixtures: x402 purchase endpoint, Streamable MCP server exposing the four upstream tools with fixture schemas, balance endpoint; scriptable delays, oversized/chunked/compressed bodies, redirects, token echoes)
- Modify: `connectors/mcp/client.py` (`_open_session`, `list_tools_async`, `call_tool_async`; Task 4 owns `_open_session` and Task 5 integrates after it lands), `app/main.py` startup and the worker entrypoint (`install_log_containment()`)
- Test: `tests/wallet/test_access_network.py`

**Interfaces:**
- Produces:
  - `PinnedConnection(endpoint: str, token: str, timeout_s: float, max_receive_bytes: int)`.
  - `pinned_http_client_factory(conn, *, inner: httpx.AsyncBaseTransport | None = None) -> McpHttpClientFactory` — client with `follow_redirects=False`, header `Accept-Encoding: identity`, transport `PinnedOriginTransport(origin, max_receive_bytes, inner or SSRFGuardAsyncTransport(https_only=True, private_networks="refuse"))`. `PinnedOriginTransport` always runs: scheme must be `https`, `scheme://host:port` equal to the pinned origin else `DestinationRefused("origin")`, a 3xx → `DestinationRefused("redirect")`, a `Content-Encoding` other than `identity` → `DestinationRefused("encoding")`, and the response stream is wrapped so more than `max_receive_bytes` raises `ResponseTooLarge` before the SDK parses it. `inner` replaces only the network leg; tests pass `httpx.ASGITransport(app=fake_apify_app)` with an `https://mcp.apify.com` base URL.
  - `async pinned_get(url, token, *, timeout_s, max_bytes, inner=None) -> tuple[int, bytes]` (same transport; balance polling).
  - `credential_scope(secrets: Iterable[str] = ())` — a context manager setting a `ContextVar` holding the known secrets and a containment flag. It is entered **before any network I/O** of an access purchase (by `WalletService` for `kind="access"`, with no known secret yet), of provisioning, of balance polling and of every executor call. `install_log_containment()` (idempotent, called from app startup and the worker) adds a `logging.Filter` to the root handlers and to the `mcp`, `httpx`, `httpcore`, `h11`, `h2`, `hpack`, `anyio`, `app`, `src` and `connectors` loggers that, only while the flag is set: drops every record of the transport loggers (`httpx`, `httpcore`, `h11`, `h2`, `hpack`) and `DEBUG` records of `mcp.*`, whatever their level, so raw transport diagnostics (headers included) never pass even before a token is known; for every other record, formats message and args once, scrubs them with the known secrets, stores the result as `msg` with `args=None`, replaces `exc_info` by the exception type name, clears `exc_text` and `stack_info`, and deletes every non-standard `LogRecord` attribute (structured `extra` fields) except the id fields `request_id`, `access_id`, `usage_id`, `purchase_id`, `credential_id`. Context vars propagate into anyio tasks, so concurrent work never changes logging elsewhere.
  - `scrub(text, secrets) -> str` (raw, URL-encoded, JSON-escaped, base64 and base64url forms → `[credential removed]`), `scrub_value(value, secrets)` (recursive over dict keys and values, lists, tuples, str, bytes decoded as UTF-8 when possible).
  - `DestinationRefused(reason)`, `ResponseTooLarge`.
  - `call_tool_async(..., pinned: PinnedConnection | None = None, inner=None, before_call: Callable[[], Awaitable[None]] | None = None)` and `list_tools_async(..., pinned=None, inner=None)` — with `pinned`, `_open_session` uses `pinned.endpoint` over Streamable HTTP, headers exactly `{"Authorization": f"Bearer {pinned.token}"}`, the pinned factory, and never calls `resolve_source_credential`, the session pool, `agent_credentials` or OAuth; `before_call` runs after `initialize()` and immediately before `session.call_tool`, and an exception from it aborts without sending `tools/call`.
- [ ] **Step 1: Write the failing tests:** `test_pinned_transport_refuses_cross_origin_and_redirect` (asserts `DestinationRefused` from `PinnedOriginTransport` and that the fake's other-origin handler saw no request), `test_dns_rebinding_to_private_address_refused` (patch `socket.getaddrinfo` against the default inner transport: first public, then `10.0.0.5`; no bearer sent), `test_allowed_hosts_setting_does_not_relax_pinned_policy`, `test_compressed_response_refused`, `test_oversized_json_and_sse_stream_cut_at_receive_limit` (through `StreamingTransport`, never ASGI, whose transport buffers whole responses: a 50 MB generated stream in 64 KB chunks; the pulled-byte counter is at most `max_receive_bytes` + one chunk), `test_scrub_removes_raw_urlencoded_json_escaped_base64_forms_and_dict_keys`, `test_sdk_logs_are_scrubbed_inside_credential_scope` (caplog at DEBUG: token-bearing `mcp-session-id`, malformed initialize result, SSE error, DEBUG message dumps, and an exception traceback containing the token — none shows the token; records outside the scope are untouched), `test_purchase_containment_before_token_known` (real `httpcore` DEBUG tracing of a response whose headers echo a token, inside `credential_scope()` with no secrets: no record carries it), `test_production_json_formatter_contained` (records rendered by `app/logging_config.py` `_JSONFormatter` with token-bearing `extra` fields, stack info and a failed-extraction exception: no token in the output), `test_before_call_abort_sends_no_tools_call`, `test_pinned_session_sends_only_given_bearer`.
- [ ] **Step 2:** Run `pytest tests/wallet/test_access_network.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/ -k "mcp_client or source_url" -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): pinned connections, receive limits and log containment for purchased access`.

### Task 5: Source classification and the generic credential guard

Depends on: Task 2, Task 4 (integrates into Task 4's `_open_session`).

**Files:**
- Create: `src/wallet/access_classify.py`
- Modify: `connectors/mcp/client.py` (`_open_session`, before any credential resolution of any transport)
- Test: `tests/db_pg/test_wallet_access_classify_pg.py`, `tests/test_mcp_duckdb_unaffected.py`

**Interfaces:**
- Produces:
  - `purchased_source_ids() -> frozenset[str]` — PG query over `purchased_access.mcp_source_id` (assigned when the access opens, so a source is classified as purchased before its projection row exists); `RequiresPostgresBackend` (the typed DuckDB-backend condition, and only it) → empty set; any other exception propagates as `SourceClassificationUnavailable`.
  - `is_purchased_source(source_id) -> bool` (same rules).
  - In `_open_session` without `pinned`: `is_purchased_source(source["id"])` runs first for every transport (stdio env secrets, preview, agent credentials, OAuth, shared secrets all come after); `True` → `PurchasedSourceRequiresExecutor`; `SourceClassificationUnavailable` → the dispatch is refused with the same exception type. Nothing is inferred from secret rows or source shape. The extra indexed query per generic forward is noted in the PR.
- [ ] **Step 1: Write the failing tests:** `test_generic_dispatch_refuses_purchased_source` (with an `mcp_secrets` row, an `agent_credentials` row and an OAuth row present for that source, each tried), `test_classification_failure_refuses_generic_dispatch` (repo raising `OperationalError`), `test_source_classified_purchased_before_projection_exists` (an `mcp_sources` row with the deterministic id inserted by hand before projection is refused generically), `test_duckdb_backend_ordinary_mcp_unaffected` (DuckDB app: source listing, invocation through a fake upstream and the grandfather seed behave as before).
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_classify_pg.py tests/test_mcp_duckdb_unaffected.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): fail-closed classification of purchased MCP sources`.

### Task 6: Access caller resolver, ownership, sharing and reach

Depends on: Task 1 (`ADAPTERS`), Task 2.

**Files:**
- Create: `app/api/wallet_caller.py`, `src/wallet/access_policy.py`
- Modify: `app/api/wallet_purchases.py` (`require_wallet_spender` becomes a thin wrapper over `resolve_wallet_caller`)
- Test: `tests/db_pg/test_wallet_access_policy_pg.py`, `tests/db_pg/test_wallet_caller_pg.py`

**Interfaces:**
- Consumes: `_agent_pat_spender`, `_mcp_bridge_spender`, `require_delegating_session` logic (moved, not duplicated); `funding_user_id_for_session`; `app.auth.access._user_group_ids`; `connection_scope_ids`, `agent_call_authority`, `CallerAuthority`.
- Produces:
  - `WalletCaller(user_id: str, agent_id: str | None, funding_user_id: str | None, human: bool, session_id: str | None, turn_id: str | None, credential_kind: str, authority: CallerAuthority)` and `resolve_wallet_caller(request, user) -> WalletCaller` (`user_id` is always the authenticated original caller: for an `AgentPrincipal` the session's human, never the agent's owner unless they are the same person): agent PAT → agent, Funding User = agent owner, `agent_pat`; MCP bridge → session's agent and Funding User, `mcp_bridge`; agent session (relay or `AgentPrincipal`) → agent, `funding_user_id_for_session`, `agent_session`; a person without an agent → `funding_user_id = user_id`, `human` per `require_human_credential`'s rule, `person_session|person_pat`. `turn_id` resolved like `WalletService._turn_id`. A co-session or any identity whose Funding User cannot be resolved → `caller_unresolved` (403) before anything else. `authority = agent_call_authority(user, agent_id)`.
  - `require_wallet_spender` returns `(Spender(agent_id, session_id, funding_user_id), user_id)` from the same resolver and still refuses non-agents with `wallet_requires_agent`.
  - `is_manager(access, caller) -> bool` — `caller.agent_id == access.buying_agent_id and caller.funding_user_id == access.funding_user_id`, or `caller.agent_id is None and caller.human and caller.user_id == access.funding_user_id`.
  - `SharingSpec(everyone: bool, group_ids: frozenset[str])`, `parse_sharing(values) -> SharingSpec` (`self`, `group:<id>`, `everyone`).
  - `set_sharing(access_id, spec, caller)` → `not_access_manager` unless `is_manager`, Funding User inactive → `sharing_beyond_reach`, then `apply_sharing(actor="manager", reach_group_ids=_user_group_ids(funding_user_id))`.
  - `finance_narrow(access_id, spec, by)` → `apply_sharing(actor="finance", lock=True)`; `finance_unlock`, `finance_revoke(access_id, by, reason)` (revoke under the access lock, then `sync_projection` of Task 8, which disables the source).
  - `AuthorizationBasis(kind, group_ids)`; `authorize_call(access, caller, now) -> AuthorizationBasis` raising `AccessDenied(code)`: `access_revoked`, `access_expired`, `access_not_active`, `access_not_shared_with_you`, `connection_not_in_scope`. Owner pair = the exact `is_manager` pair (agent and Funding User both equal, or the Funding User without an agent); else `share_everyone`; else `caller groups(funding_user_id of the caller) ∩ access groups ∩ groups(access.funding_user_id)` non-empty; the access's Funding User must be active. Scope predicate, exactly: when `caller.agent_id is not None and not is_manager(access, caller)`, `connection_scope_ids(caller.authority)` must be `None` or contain `access.mcp_source_id`. Admin never short-circuits.
  - `usable_accesses(caller, adapter: str | None = None, now) -> list[dict]` — iterates `ADAPTERS` when `adapter` is `None`; the owner pair's own first, then latest `expires_at`. No module-level cache: every call reads Postgres.
- [ ] **Step 1: Write the failing tests:** `test_resolver_identity_per_credential_kind` (agent PAT, bridge, relay session, AgentPrincipal, person session, person PAT, co-session → `caller_unresolved`), `test_shared_agent_for_other_user_is_not_owner_pair` (call, discovery via `usable_accesses`, auto-selection and the scope exception all refuse), `test_manager_is_exactly_agent_for_funding_user` (agent for B and owner C are not managers of A's access), `test_empty_sharing_is_owner_pair_only`, `test_sharing_beyond_reach_refused`, `test_everyone_always_within_reach`, `test_group_share_ends_when_funding_user_leaves_group`, `test_group_share_uses_callers_funding_user_groups`, `test_inactive_funding_user_disables_access`, `test_recipient_cannot_manage`, `test_admin_without_share_is_denied`, `test_selected_agent_needs_source_in_scope_except_owner_pair_agent`, `test_shared_but_out_of_scope_agent_refused` (agent X bought for A with sharing `everyone`; X acting for B in `selected` mode without the source in scope → `connection_not_in_scope`), `test_agent_principal_user_id_is_original_caller`, `test_usable_accesses_order_and_all_adapters`, `test_wallet_spender_unchanged` (existing purchase tests still pass through the wrapper).
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_policy_pg.py tests/db_pg/test_wallet_caller_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `tests/db_pg/test_wallet_purchases_api.py tests/db_pg/test_wallet_agent_pat.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): access caller identity, ownership, sharing and reach`.

### Task 7: Keep purchased sources out of generic MCP paths; selected-scope agents

Depends on: Task 5, Task 6.

**Files:**
- Modify: `app/api/mcp_policy.py` (`visible_mcp_source_ids`), `src/mcp_source_grants.py` (grandfather seed), `app/api/admin_mcp.py`, `app/api/admin_source_connections.py` (if it mutates sources), the generic grant API (`POST /api/admin/grants` path for `resource_type=mcp_source`), `app/resource_types.py` (MCP_SOURCE `list_blocks`), `app/services/per_user_connections.py`, `app/chat/tool_approvals.py`, `app/api/agent_tool_approvals.py`, `app/web/router.py` (admin MCP pages), `src/agent_scope_intersection.py` (`connection` branch)
- Test: `tests/db_pg/test_purchased_source_isolation_pg.py`

**Interfaces:**
- Consumes: `purchased_source_ids`, `is_purchased_source` (Task 5); `usable_accesses`, `WalletCaller` (Task 6).
- Produces, per consumer of `mcp_sources`:

| Consumer | Purchased source |
|---|---|
| `visible_mcp_source_ids` | subtracted from granted and ungated sets |
| grandfather seed | skipped |
| `resource_types.py` MCP_SOURCE blocks (Access page) | hidden |
| `POST /api/admin/grants` with `mcp_source` | `409 purchased_access_managed` |
| `admin_mcp.py` mutating routes (source PUT/DELETE, secret PUT/DELETE, OAuth register/client, introspect, classify, test, materialize, grants add/remove, `POST /mcp-tools` on it) | `409 purchased_access_managed` |
| `GET /api/admin/mcp-sources` and admin MCP web pages | shown read-only with `purchased_access_id`, `editable: false` |
| `visible_passthrough_sources` → Library, `source_detail_payload` | hidden (no tools; Library is unchanged) |
| `per_user_connections.py`, `tool_approvals.py`, `agent_tool_approvals.py` | hidden |
| scope write gate (`connection` branch) | accepted when in `usable_accesses` of the writer as a person |

- [ ] **Step 1: Write the failing tests:** `test_purchased_source_never_visible_through_generic_grants` (no grant rows; an Everyone grant inserted directly; removing every group from its sharing — still not generically visible), `test_grandfather_seed_skips_purchased_source`, `test_admin_routes_refuse_purchased_source` (parametrized over every route in the table), `test_generic_grant_api_refuses_purchased_source`, `test_consumers_hide_purchased_source` (parametrized over the hidden rows), `test_selected_agent_scope_accepts_usable_purchased_source`, `test_scope_write_refuses_unusable_purchased_source`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_purchased_source_isolation_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/ -k "mcp_source_grant or passthrough or admin_mcp or agent_scope" -q` and `tests/test_mcp_duckdb_unaffected.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased sources stay outside generic MCP paths`.

### Task 8: Provisioning and recovery

Depends on: Task 1, Task 2, Task 3 (`AccessCapture`, `redeliver`, `redeliver_settled`, `purchase_for_credential`), Task 4.

**Files:**
- Create: `src/wallet/access_provision.py`
- Test: `tests/db_pg/test_wallet_access_provision_pg.py`

**Interfaces:**
- Consumes: repo operation and fencing methods (Task 2), `AccessAdapter.extract` (Task 1), `list_tools_async(pinned=, inner=)`, `credential_scope`, `scrub` (Task 4), `mcp_sources_repo().upsert`, `enqueue_notice` (`wallet_repo()`).
- Produces:
  - `RecoveryCapture(credential_id, operation_token)` implementing Task 3's `AccessCapture` through `store_recovery` (atomic first-success rule under the access lock and operation fence).
  - `async provision(credential_id: str, operation_token: str, *, inner=None) -> ProvisionResult(status: Literal["active","failed","lost_race","waiting"], reason: str | None)` — inside `credential_scope`: read the recovery copy; none yet → `waiting`, nothing changed; `extract(status, body, purchased_at=purchase_for_credential(credential_id)["reserved_at"], now)` (the purchase's immutable reservation time, on the first run and on every resume); `store_credential` under the fence; validate with `list_tools_async(..., pinned=PinnedConnection(adapter.mcp_endpoint, token, access_provision_timeout_seconds, access_max_receive_bytes))` under `asyncio.wait_for`, requiring every pinned `upstream_name`; then `activate_credential(credential_id, operation_token, …)` — `False` → `lost_race` (nothing else touched; the vault row is left for cleanup). Extraction or validation failure → `fail_credential(credential_id, operation_token, reason)`, notice `access.provisioning_failed` (dedupe per credential) to finance, recovery copy kept until `recovery_expires_at`.
  - `sync_projection(access_id) -> None` — the only writer of the projection, called after activation, revoke, expiry and by the reconciler: inside `access_lock(access_id)`, `enabled = projection_state(...)`, then `mcp_sources_repo().upsert(id=access.mcp_source_id, name=f"purchased-{adapter}-{access_id[:8]}", transport="http", url=adapter.mcp_endpoint, auth_method="bearer", scope="shared", enabled=enabled, …)` while the row lock is held (revoke and expiry take the same lock first, so a delayed sync can never enable a revoked or expired access), then `set_projection_enabled`. After a successful sync for an active credential: delete the recovery vault row, `clear_recovery`, `mark_projection_done`. Its failure never changes the credential's status.
  - `async resume(credential_id, *, inner=None) -> ResumeResult` — the single recovery entry point for Task 9 replays and Task 15. It claims the operation only when its lease has expired (`claim_operation`; a live lease → `in_progress`, nothing done) and applies this table to the linked purchase (`purchase_for_credential`) and the kept recovery copy:

| Linked purchase | Recovery copy | Action |
|---|---|---|
| none | — | lease expired → `fail_credential("abandoned")` |
| `reserved` | — | nothing (the wallet releases a stale reservation; a later run sees `released`) |
| `refused`, or `released` without a signature | any | `fail_credential("purchase_refused")`, recovery deleted |
| `released` after signing (authorization expired unused) | any | `fail_credential("purchase_released")`, recovery deleted; no money moved |
| `signed` | 2xx | `provision` |
| `signed`, no delivered response, before `valid_before` | none or non-2xx | `redeliver` with `RecoveryCapture`, then `provision` |
| `signed`, after `valid_before` | none or non-2xx | nothing; the chain settles or releases it |
| `settled` | 2xx | `provision` |
| `settled` | none or non-2xx | `settled_replay` → `redeliver_settled`, then `provision`; otherwise `fail_credential("delivery_unrecoverable")` + notice `access.delivery_unrecoverable` to finance (visible, no further payment) |
| `signed` or `settled`, `provision` already failed | 2xx | stays `failed`; only finance `reprovision` retries |
- [ ] **Step 1: Write the failing tests:** `test_provision_activates_and_projects`, `test_recovery_transition_table` (one case per row), `test_settlement_before_capture` (purchase settled with no captured response: redelivered when `settled_replay`, else `delivery_unrecoverable`, with exactly one authorization ever signed), `test_signed_undelivered_after_valid_before_waits_for_chain`, `test_crash_after_capture_uses_purchase_reserved_at`, `test_resume_does_not_steal_live_lease`, `test_revoke_racing_delayed_projection_stays_disabled` (a sync paused before its upsert while revoke waits on the lock: the source ends disabled), `test_crash_between_source_upsert_and_state_still_classified_purchased`, `test_validation_requires_pinned_tools`, `test_extraction_failure_marks_failed_and_notifies_without_token`, `test_stale_completion_cannot_supersede_newer_generation`, `test_revoke_during_validation_prevents_activation`, `test_projection_failure_after_activation_keeps_active` (then `sync_projection` retried succeeds), `test_source_enabled_derived_from_authoritative_state`, `test_delayed_reprovision_does_not_extend_expiry`, `test_provision_logs_contain_no_token` (caplog at DEBUG over the whole run).
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_provision_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): provision purchased access with fenced activation`.

### Task 9: Purchase orchestration (operation before payment)

Depends on: Task 1, Task 2, Task 3, Task 6, Task 8.

**Files:**
- Create: `src/wallet/access.py`
- Test: `tests/db_pg/test_wallet_access_buy_pg.py`

**Interfaces:**
- Consumes: `open_operation` (Task 2), `WalletService.purchase(capture=)` (Task 3), `WalletCaller`, `parse_sharing`, reach rule (Task 6), `provision`, `sync_projection`, `resume`, `RecoveryCapture` (Task 8).
- Produces:
  - `BuyAccessRequest(adapter, amount_usd, purpose, sharing: list[str], renew_access_id: str | None, idempotency_key: str, quote_only: bool = False)`.
  - `AccessView` (Pydantic, `app/api/wallet_access_models.py`, created here): `access_id, mcp_source_id, adapter, status, expires_at, balance_usd, balance_status, balance_observed_at, sharing {everyone, group_ids, locked}, buying_agent_id, funding_user_id, purchase_id, purchase_state, tools, is_manager`. The only shape any route returns; never a vault key or token.
  - `async buy_access(caller: WalletCaller, req, *, service, inner=None) -> tuple[AccessView, bool] | PurchaseQuote` (bool = created):
    1. `adapter_for`; wallet network equals `adapter.network_key` else `access_network_unavailable`; amount rules; sharing parsed and checked against the Funding User's reach — all before any row is written.
    2. `quote_only` → `service.purchase(..., quote_only=True)`; returns the quote; writes nothing.
    3. `open_operation` (new access or renewal; renewal requires `is_manager`, not revoked). This takes the pending slot **before** reservation. `OperationConflict` → `idempotency_conflict`; `RenewalInFlight` → `renewal_in_flight`.
    4. Existing operation (`created=False`): `active` → the view; `pending` → `resume` (Task 8 table; a live lease answers `in_progress` with the view and is never claimed); `failed` → the view with status. Never a second reservation.
    5. New operation: `service.purchase(Spender(...), PurchaseRequest(kind="access", access_credential_id=…, access_operation_token=…, access_fingerprint=…, url=adapter.purchase_url(...), …), capture=RecoveryCapture(credential_id, operation_token))`; the purchase's `reserved_at` is the expiry anchor, read from the purchase row whenever needed. `access_operation_lost` (the lease expired and the operation was claimed or abandoned) → the current view, without paying. Any other `WalletRefused` → `fail_credential(reason="purchase_refused")` (releases the slot) and re-raise.
    6. `provision` then `sync_projection`; return the view (status may be `provisioning_failed`).
  - The process may die after any numbered step; Task 15 calls `resume`, which applies Task 8's table; an active credential without projection gets `sync_projection`.
  - `duplicate_intent` (600 s) applies to access purchases as to any purchase on the same mandate: a second identical buy within ten minutes is refused; documented.
- [ ] **Step 1: Write the failing tests:** `test_buy_access_returns_no_token_anywhere` (view, audit params, notices, caplog at DEBUG), `test_quote_only_creates_nothing` (no access, credential, recovery or purchase row), `test_sharing_and_network_checked_before_any_row`, `test_retry_same_key_returns_same_access_without_payment` (signer called once), `test_retry_with_different_sharing_conflicts`, `test_concurrent_same_key_retries_one_payment`, `test_concurrent_renewals_one_payment` (different keys and different mandates; exactly one authorization signed and dispatched; loser `renewal_in_flight` with no reservation), `test_expired_lease_holder_cannot_pay` (barrier: buyer A paused after `open_operation` and before reservation; its lease expires; the reconciler abandons it; buyer B renews through another mandate and pays; A resumes → `access_operation_lost`; exactly one authorization dispatched in total), `test_renewal_replay_finds_any_generation`, `test_refused_purchase_releases_slot`, `test_crash_at_every_boundary_recovers` (fault injection after `open_operation`, after reserve, after sign, after capture, after `record_send`, after vault credential write, after activation: each ends active or `provisioning_failed` after `resume`, with one authorization), `test_renewal_by_non_manager_refused`, `test_renewal_of_revoked_access_refused`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_buy_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): buy purchased access with an operation taken before payment`.

### Task 10: Renewal and reprovision concurrency

Depends on: Task 8, Task 9.

**Files:**
- Modify: `src/wallet/access.py` (`reprovision`), `src/wallet/access_provision.py`
- Test: `tests/db_pg/test_wallet_access_renewal_pg.py`

**Interfaces:**
- Produces: `async reprovision(access_id, by, *, inner=None) -> AccessView` — `claim_operation(latest failed credential with a recovery copy, from_statuses={"failed"})`; `None` → `renewal_in_flight`; then `provision` + `sync_projection` with the new token.
- [ ] **Step 1: Write the failing tests:** `test_renewal_activates_new_generation_after_validation`, `test_failed_renewal_keeps_previous_active`, `test_reprovision_and_renewal_overlap_one_wins`, `test_late_reprovision_of_old_generation_cannot_supersede`, `test_reprovision_without_recovery_copy_refused`, `test_superseded_token_still_scrubbed_within_scrub_window`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_renewal_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): serialized renewal and reprovision`.

### Task 11: Access executor and usage ledger

Depends on: Task 1, Task 2, Task 4, Task 5, Task 6.

**Files:**
- Create: `src/wallet/access_executor.py`
- Test: `tests/db_pg/test_wallet_access_executor_pg.py`

**Interfaces:**
- Consumes: `adapter_tool` (Task 1), usage and `scrub_set` (Task 2), `PinnedConnection`, `credential_scope`, `scrub_value`, `DestinationRefused`, `ResponseTooLarge`, `call_tool_async(pinned=, before_call=, inner=)` (Task 4), `WalletCaller`, `authorize_call`, `usable_accesses` (Task 6), `check_rate_limit` (`app/api/mcp_policy.py`).
- Produces:
  - `AccessCallResult(ok, access_id, usage_id, text, data, truncated, error)`.
  - `async execute(exposed_tool, arguments, caller: WalletCaller, *, access_id=None, reported_transport=None, inner=None) -> AccessCallResult`:
    1. `adapter_tool` else `access_tool_unknown`; drop `access_id` from `arguments`; validate against the pinned schema with `jsonschema` → `invalid_arguments`.
    2. Resolve the access (given id or first of `usable_accesses(caller, adapter.key)`); none → `no_purchased_access`.
    3. `authorize_call`; denial → `record_denied` and return the code.
    4. `check_rate_limit(f"purchased:{access_id}", caller.funding_user_id, access_rate_limit_per_minute)` → `rate_limited` (recorded as denied; route maps to 429 with `Retry-After: 60`; buckets are per process, stated in the PR).
    5. Snapshot `scrub_set` tokens and the active credential (vault read); missing → `credential_unavailable` (denied).
    6. `start_usage` committed before any network I/O.
    7. Inside `credential_scope(snapshot)`: `call_tool_async(source, upstream_name, arguments, pinned=PinnedConnection(adapter.mcp_endpoint, token, access_call_timeout_seconds, access_max_receive_bytes), before_call=revalidate)` under `asyncio.wait_for`. `revalidate` re-reads the access and credential and re-runs `authorize_call` and the "same active generation" check; a failure raises `AccessDenied` before `tools/call` is sent. A call already sent completes and is recorded; revocation does not abort it.
    8. Finalize: ok; `is_error` → `upstream_error`; `TimeoutError` → `timeout`; `CancelledError` → `cancelled` then re-raise; `DestinationRefused` → `upstream_error`/`destination_refused`; `ResponseTooLarge` → `upstream_error`/`response_too_large`; `AccessDenied` from `revalidate` → `denied` with its code; other → `upstream_error`. A failed finalize is left for the reconciler (`unknown`); never retried.
    9. Result: `scrub_value` with the snapshot, cut at `access_max_result_bytes` (`truncated`). Errors carry codes only; logs carry ids, tool, outcome and exception type name only.
- [ ] **Step 1: Write the failing tests:** `test_usage_row_exists_before_dispatch`, `test_outcomes_ok_error_timeout_cancelled_too_large`, `test_denied_call_recorded_with_code`, `test_revalidated_right_before_tools_call` (pause the fake during `initialize`; parametrized: revoke, expire, remove the group, deactivate the Funding User, drop the source from the agent's scope; assert the fake never received `tools/call` and the row is `denied`), `test_exact_credential_only`, `test_result_scrubbed_with_snapshot_even_if_generation_deleted_mid_call`, `test_errors_never_carry_upstream_text_or_token`, `test_arguments_validated_against_pinned_schema`, `test_ledger_has_no_arguments_or_bodies`, `test_basis_records_overlapping_groups`, `test_rate_limit_finite_and_keyed`, `test_no_process_cache_of_purchased_access` (insert a share directly between two calls; the second call sees it).
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_executor_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same → PASS.
- [ ] **Step 5:** Commit `feat(wallet): one executor and usage ledger for purchased access`.

### Task 12: REST and CLI for agents and users

Depends on: Task 6, Task 9, Task 10, Task 11.

**Files:**
- Create: `app/api/wallet_access.py`; extend `app/api/wallet_access_models.py`
- Modify: `app/main.py`, `app/auth/pat_resolver.py`, `cli/commands/wallet.py`, `app/web/templates/agents.html` (connection picker also fetches `GET /api/v1/wallet/access` and offers each usable access's `mcp_source_id` as "Purchased access: <adapter> (expires …)"), `src/audit_events.py`, `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, the two parity sweeps, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`
- Test: `tests/db_pg/test_wallet_access_api.py`, `tests/test_cli_wallet.py`, `tests/test_agents_page_wallet.py`

**Interfaces:**
- Produces (all resolve `WalletCaller` first; models in `wallet_access_models.py`):

| Method + path | Model in / out | Identity | Audit | CLI | MCP / native tool |
|---|---|---|---|---|---|
| `POST /api/v1/wallet/access` | `BuyAccessBody` / `AccessView` (201 created, 200 replay) or `PurchaseQuoteView`; 402 refusals | agent caller + switch | `wallet.access.buy` | `agnes wallet access buy` | `wallet_buy_access` |
| `GET /api/v1/wallet/access?adapter=` | — / `AccessList` | any resolved caller | READ `wallet.access.read` | `agnes wallet access list` | `wallet_access_list` |
| `GET /api/v1/wallet/access/{access_id}` | — / `AccessView` (404 unless usable or managed) | any | READ `wallet.access.read` | `agnes wallet access show` | `_EXEMPT`: covered by `wallet_access_list` |
| `PUT /api/v1/wallet/access/{access_id}/sharing` | `SharingBody` / `AccessView`; 403 codes | manager | `wallet.access.share` | `agnes wallet access share` | `wallet_access_share` |
| `GET /api/v1/wallet/access/{access_id}/usage?since&group_by` | — / `AccessUsageList` | manager or finance | READ `wallet.access.usage.read` | `agnes wallet access usage` | `wallet_access_usage` (own accesses) |
| `POST /api/v1/wallet/access/tools/{tool}/call` | `AccessCallBody {arguments, access_id?}` / `AccessCallResponse {ok, access_id, usage_id, result, truncated}`; 403 denials, 404 `no_purchased_access`/`access_tool_unknown`, 422 `invalid_arguments`, 429 `rate_limited`, 502 upstream codes, 504 `timeout` | any resolved caller | `wallet.access.call` | `agnes wallet access call <tool>` | `_EXEMPT`: reached by the per-tool `apify_*` tools |

  - `X-Agnes-Transport` is stored as `reported_transport` only; `credential_kind` comes from the resolver.
  - `app/auth/pat_resolver.py`: `_AGENT_PAT_ALLOWED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...]` checked after the exact set, anchored single-segment patterns for `GET|PUT ^/api/v1/wallet/access/[^/]+(/sharing)?$`, `GET ^/api/v1/wallet/access/[^/]+/usage$`, `POST ^/api/v1/wallet/access/tools/[^/]+/call$`; `POST` and `GET /api/v1/wallet/access` join the exact set.
- [ ] **Step 1: Write the failing tests:** `test_buy_requires_agent_and_switch`, `test_buy_201_then_200_replay`, `test_buy_response_never_contains_token`, `test_list_shows_shared_and_owned_only`, `test_share_by_agent_for_funding_user`, `test_agent_pat_of_owner_cannot_manage_other_funding_users_access`, `test_share_by_recipient_forbidden`, `test_call_route_maps_executor_codes_to_status`, `test_call_works_with_wallet_switch_off`, `test_credential_kind_server_derived_transport_self_reported`, `test_agent_pat_patterns_exact` (`/api/v1/wallet/access/x/y/sharing`, a trailing slash, another method refused), `test_duckdb_backend_501`, `test_agents_picker_lists_usable_purchased_access` (select an access returned by `GET /api/v1/wallet/access`, save its `mcp_source_id` as a connection of a `selected` agent through the agents API, assert the scope row holds it); CLI `test_cli_access_buy_share_usage`, `test_cli_access_call_prints_error_code_and_exits_nonzero`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_api.py tests/test_cli_wallet.py tests/test_agents_page_wallet.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/test_api_design_rules.py tests/test_api_response_typing_ratchet.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py tests/test_cli_api_parity.py tests/test_route_auth_guard.py tests/test_api_docs_coverage.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py -q` and the OpenAPI snapshot test → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access API and CLI`.

### Task 13: Agent tools on every runtime

Depends on: Task 12.

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (hand-written `wallet_buy_access`, `wallet_access_list`, `wallet_access_share`, `wallet_access_usage`, `apify_search_actors`, `apify_fetch_actor_details`, `apify_call_actor`, `apify_get_dataset_items`; each adapter tool sets `__doc__` from `AdapterTool.description` before `@tool`; `_wallet_call` gains `headers_extra`), `FOUNDATION_TOOL_NAMES` (literal names), `MCP_TOOL_POSTURE`, `_FEATURE_GATED_TOOL_GROUPS` (`wallet_buy_access` hidden with the switch off; the others always listed), `app/chat/runner.py` (`_wallet_request(method, path, payload, headers=None)`; same eight tools in `_wallet_mcp_server`; `_NATIVE_READ_ONLY_WALLET_TOOLS` = `mcp__agnes-wallet__` + `wallet_access_list`, `wallet_access_usage` and every non-mutating adapter tool, consulted by `_mcp_tool_is_read_only`; `_MANDATE_AUTHORIZED_TOOLS` gains `wallet_buy_access`, `wallet_access_share` and every adapter tool, including `apify_call_actor`), `app/chat/kai_engine_provider.py` (`_MANDATE_AUTHORIZED_TOOLS` gains the same names)
- Test: `tests/test_mcp_wallet_agent_tools.py`, `tests/test_runner_wallet_tools.py`, `tests/test_kai_engine_provider.py`, `tests/db_pg/test_wallet_access_transports_pg.py`

**Interfaces:**
- Consumes: Task 12 routes.
- Produces: tools with parameters exactly the pinned schema properties plus `access_id: str = ""`; annotations `read_only = not mutating`, `open_world=True`; results JSON text; errors `{error}`; never raise. Approval decisions, identical on native and kai: every new tool runs without an approval card, interactive or headless (workspace-policy denials still apply). Reads — `wallet_access_list`, `wallet_access_usage`, `apify_search_actors`, `apify_fetch_actor_details`, `apify_get_dataset_items` — are read-only; `wallet_buy_access`, `wallet_access_share` and `apify_call_actor` are mandate-authorized (spending prepaid credit of access already bought is inside the mandate's autonomy; it is bounded by the purchase amount, expiry, revocation, the rate cap and the usage ledger). The `mutating` flag still sets the MCP annotation and the ledger, never an approval. Existing wallet classifications unchanged.
- [ ] **Step 1: Write the failing tests:** `test_adapter_tool_signatures_match_pinned_schema` (parameter names == schema properties + `access_id`), `test_adapter_tools_never_use_upstream_descriptions`, `test_runner_registers_access_tools`, `test_same_approval_decision_per_tool_on_native_and_kai` (real `ApprovalGate.check`, interactive and headless; no new tool gets a card, `apify_call_actor` included), `test_headless_run_calls_apify_call_actor_without_approval` (`run_one_shot` with a mandate and a shared access against the fake Apify: `apify_call_actor` executes, no approval card is created, a usage row `ok` exists), `test_existing_wallet_classifications_unchanged`, `test_cross_human_call_and_discovery_on_every_surface` (A's unshared access: B's run of the shared agent gets `no_purchased_access` through REST, the native tool, the Streamable transport and the SSE transport), `test_bought_access_callable_without_reregistration` (two `create_app()` instances on one Postgres database; the second app's Streamable transport is started before the purchase on the first; its foundation tool's self-call is pointed at the second app with `httpx.ASGITransport(app=app2)`; a recipient's agent calls `apify_search_actors` → ok, usage row on app2), `test_sse_and_streamable_hit_same_executor`.
- [ ] **Step 2:** Run `pytest tests/test_mcp_wallet_agent_tools.py tests/test_runner_wallet_tools.py tests/test_kai_engine_provider.py tests/db_pg/test_wallet_access_transports_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `pytest tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchased access tools for agents`.

### Task 14: Finance surface

Depends on: Task 6, Task 10, Task 12 (merge order 12 → 13 → 14 for the shared registration files).

**Files:**
- Modify: `app/api/wallet_finance.py` (or a new `app/api/wallet_finance_access.py` if it passes 600 lines), `app/api/wallet_access_models.py`, `cli/commands/admin_wallet.py`, `app/api/mcp/foundation_tools.py` (`wallet_access_overview`, read-only, WALLET grant), registrations as in Task 12
- Test: `tests/db_pg/test_wallet_access_finance_pg.py`, `tests/test_cli_admin_wallet.py`

**Interfaces:**
- Produces (finance gate via `_wallet_manager` + `require_human_credential` on writes; not gated by the switch):

| Method + path | Out | Audit | CLI (`agnes admin wallet access …`) | MCP |
|---|---|---|---|---|
| `GET /api/v1/wallet/finance/access?status&adapter&funding_user_id` | `FinanceAccessList` (view + per-outcome usage) | READ `wallet.access.finance.read` | `list` | `wallet_access_overview` |
| `GET /api/v1/wallet/finance/access/usage?since&until&group_by&format=json\|csv` | `AccessUsageList` / CSV with an overlap note for `group` | READ `wallet.access.finance.read` | `usage` | `wallet_access_overview` |
| `PUT /api/v1/wallet/finance/access/{id}/revocation` `{reason}` | `AccessView` | `wallet.access.revoke` | `revoke` | `_EXEMPT` (human-only write) |
| `PUT /api/v1/wallet/finance/access/{id}/sharing` | `AccessView` (narrow + lock, atomic) | `wallet.access.narrow` | `narrow` | `_EXEMPT` |
| `DELETE /api/v1/wallet/finance/access/{id}/sharing-lock` | 204 | `wallet.access.unlock` | `unlock` | `_EXEMPT` |
| `POST /api/v1/wallet/finance/access/{id}/provisioning` | `AccessView` (re-run provisioning) | `wallet.access.reprovision` | `reprovision` | `_EXEMPT` |
| `POST /api/v1/wallet/finance/access/{id}/test-calls` `{tool, arguments}` | `AccessCallResponse` (executor, `credential_kind="admin_test"`, under the finance person's own authority) | `wallet.access.test` | `test` | `_EXEMPT` |

- [ ] **Step 1: Write the failing tests:** `test_finance_list_shows_usage_and_balance_status`, `test_usage_csv_group_overlap_note`, `test_revoke_stops_next_call_and_is_sticky`, `test_narrow_is_atomic_with_lock`, `test_finance_cannot_widen`, `test_provisioning_route_reprovisions`, `test_test_calls_go_through_executor`, `test_non_finance_forbidden`, `test_agent_credentials_cannot_use_finance_routes`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_finance_pg.py tests/test_cli_admin_wallet.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus the Task 12 Step 4 guards → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance view and controls for purchased access`.

### Task 15: Reconciler for operations, expiry, usage, balance and cleanup

Depends on: Task 2, Task 4, Task 8, Task 9.

**Files:**
- Create: `src/wallet/access_reconcile.py`
- Modify: `app/worker/kinds_wallet_reconcile.py` (runs `asyncio.run(reconcile_access(now))` after `reconcile_once`, each isolated), app startup and worker startup (`install_log_containment()`)
- Test: `tests/db_pg/test_wallet_access_reconcile_pg.py`

**Interfaces:**
- Produces `async reconcile_access(now, *, inner=None) -> AccessReconcileReport(resumed, failed_operations, expired, notices, balances, stale_usage, cleaned)`:
  1. `stale_operations(now)` → `resume` for each (Task 8 table, which also covers purchases the wallet reconciler has just settled or released).
  2. `projection_pending()` → `sync_projection`.
  3. `expire_due(now)` → `sync_projection` (disables), notice `access.expired` to the Funding User.
  4. `expiring_between(now, now + access_expiry_notice_hours)` → notice `access.expiring` (dedupe per credential).
  5. `mark_stale_usage_unknown(now - access_call_timeout_seconds - access_usage_unknown_after_seconds)`.
  6. Active credentials with `balance_observed_at` older than `access_balance_poll_minutes`: inside `credential_scope`, `await pinned_get(adapter.balance_url, token, …)` → `parse_balance` → `record_balance` (failure or `None` → `unknown`); below `access_low_balance_usd` → notice `access.low_balance` to the Funding User and finance, once per credential per UTC day.
  7. `cleanup_due(now)`: delete the vault rows of every credential past `cleanup_after` (active, revoked, failed or superseded alike, but never one still inside `scrub_until`), and recovery rows past `recovery_expires_at`; orphan `wallet_access/*` vault rows with no credential row are deleted after `access_recovery_retention_days`.
- [ ] **Step 1: Write the failing tests:** `test_reconciler_resumes_pending_operations` (one fixture per crash boundary of Task 9), `test_abandoned_operation_releases_slot`, `test_expired_access_disabled_and_notified`, `test_expiry_notice_once`, `test_stale_usage_becomes_unknown`, `test_balance_failure_is_unknown_not_zero`, `test_low_balance_notice_once_per_day`, `test_cleanup_covers_active_revoked_failed_superseded_and_orphans`, `test_cleanup_waits_for_scrub_window`, `test_access_reconcile_failure_does_not_block_wallet_reconcile`, `test_reconcile_logs_contain_no_token`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_wallet_access_reconcile_pg.py -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the same plus `tests/db_pg/test_wallet_reconcile_pg.py tests/test_audit_nonhttp_posture.py` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconcile purchased access operations, expiry, usage and balance`.

### Task 16: Access tab on the finance page

Depends on: Task 14.

**Files:**
- Create: `web/src/features/wallet/AccessTab.tsx`
- Modify: `web/src/features/wallet/WalletTabs.tsx`, `web/src/features/wallet/api.ts`, `web/src/features/wallet/types.ts`, `web/src/routes/wallet.tsx` as needed
- Test: `web/src/routes/wallet.test.tsx`

**Interfaces:**
- Consumes: Task 14 routes typed from `schema.d.ts`.
- Produces: an "Access" tab: accesses (adapter, buying agent, Funding User, status, expiry, balance with "unknown" shown as such plus observation time, sharing with a lock badge, calls by outcome), usage with group-by and CSV link and the overlap note, actions Revoke (confirmation + reason), Narrow (group picker limited to the current set), Unlock, Reprovision (only `provisioning_failed`). `web/src/patterns/` archetypes and `--ds-*` tokens only.
- [ ] **Step 1: Write the failing tests:** `renders accesses with unknown balance`, `revoke asks for confirmation and reason`, `reprovision only for provisioning_failed`, `group usage shows the overlap note`.
- [ ] **Step 2:** Run `pnpm --dir web test -- wallet` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): access tab on the wallet page`.

### Task 17: Documentation and release hygiene

Depends on: Tasks 1–16.

**Files:**
- Create: `changelog.d/wallet-purchased-access.md` (`### Added`, experimental), `app/user_docs/purchased-access.md` (no `requires:`; calling works with the switch off)
- Modify: `app/user_docs/agent-wallet.md` (buying section, link to the new page), `docs/on-prem-deployment.md` Appendix A (`agi.apify.com`, `mcp.apify.com`, contacted from the API server and worker only when access is bought, called or polled), `docs/api-reference.md`, `CONTRIBUTING.md` (sync-map row: adding an Access Adapter changes the registry, its foundation and runtime tools, approval classifications and docs together), the spec's status line
- [ ] **Step 1:** User pages: buying (Base mainnet, whole dollars, minimum 1 USD, 14 days from purchase, non-refundable, ten-minute duplicate rule), sharing and reach ("leaving a group ends that share"), calling and `access_id`, finance controls, renewal as a new purchase and that older runs are not reachable, and the honest limit of credential scrubbing. Name pages by path.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` and `pytest tests/test_user_docs.py tests/test_changelog_integrity.py tests/test_document_links.py tests/test_api_docs_coverage.py -q` → PASS.
- [ ] **Step 3:** `source .venv/bin/activate`; `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q` → PASS.
- [ ] **Step 4:** Commit `docs(wallet): purchased access user guide, on-prem egress, changelog`.

### Task 18: Mainnet acceptance (manual, with Petr)

On the dev instance with a `base` wallet holding a few USD; results in the PR.

- [ ] An agent with a 2 USD mandate buys 1 USD of Apify access with sharing `self`; transcript, purchase row, audit, notices and logs contain no token; the purchase settles on Base.
- [ ] The agent runs all four operations: `apify_search_actors`, `apify_fetch_actor_details`, `apify_call_actor` (a cheap public Actor), `apify_get_dataset_items` on that run's dataset; usage shows four `ok` rows.
- [ ] A colleague's agent cannot see or call the access until the buying agent shares with a group both belong to; then it can, in the same session, through the kai engine; usage shows both callers.
- [ ] Finance narrows to `self` (locked); the agent's widening is refused `sharing_locked`; finance revokes; the next call is refused `access_revoked`.
- [ ] The finance page shows a balance; with the balance endpoint blocked it shows `unknown`.

## Rulings

Decided here and recorded in the spec and ADR-0011 (product decisions of Petr are unchanged):

1. **Credential containment** — operation before payment, typed metadata projection (no header or claim text), capture before persistence with first-success preservation, recovery copy only in the vault, kind checked before fingerprint on replay, `paid_fetch` blocked from adapter purchase paths (Tasks 2, 3, 9).
2. **Recovery copy** — no person reads it in release one; finance can only re-run provisioning; deleted after projection or retention (Tasks 8, 10, 15).
3. **Logging and redaction** — log containment through a context-scoped filter entered before any network I/O (transport loggers dropped even before a token is known, structured extras and stack text removed, verified with the production JSON formatter); typed error codes; scrubbing of every generation in the call's snapshot; a merchant encoding its credential some unforeseen way remains a documented residual risk (Tasks 4, 11, 17).
4. **Destinations** — adapter-pinned endpoint with explicit tool selection, HTTPS, public address pinned at connect time, no redirects, identity encoding, origin check on every request, receive-time byte limit; independent of the instance's MCP URL switches; paying any merchant per call stays open (Task 4).
5. **Identity and ownership** — one resolver for every surface; owner pair is the exact (agent, Funding User) pair for calls, discovery, auto-selection, management and the scope exception; unresolved identities are refused first (Task 6).
6. **Sharing** — own tables, deny by default, one atomic `apply_sharing` for manager and finance with defined narrowing; a manager may narrow while locked; reach checked at every call; finance revocation sticky (Tasks 2, 6).
7. **Generic MCP paths** — every consumer enumerated in Task 7; classification fails closed except for the typed DuckDB-backend condition (Task 5).
8. **Tools and approvals** — pinned names, descriptions and schemas; arguments validated server-side; identical approval decisions on native and kai: reads and the autonomous `wallet_buy_access`/`wallet_access_share` run without a card (sharing is the agent's own decision, Petr), `apify_call_actor` and every adapter tool also run without a card, headless included (Petr: no human approval inside a mandate); prepaid spend is bounded by the purchase amount, expiry, revocation, the rate cap and the usage ledger (Task 13).
9. **Executor** — one REST route for every surface; revalidation right before `tools/call`; calls already sent complete and are recorded; usage row before dispatch; finite per-process rate cap (Task 11).
10. **Attribution** — `credential_kind` server-derived; transport header recorded as self-reported only (Task 12).
11. **Renewal, reprovision and recovery** — one pending slot per access taken before reservation; its operation token and lease are validated atomically inside `reserve_purchase` and `mark_signed`, a live lease is never claimed, and an expired holder cannot pay; recovery follows one transition table; first-success recovery capture and the credential write are atomic under the access lock and fence; activation is fenced by token and generation; the projection's source id exists from the access's opening and `enabled` is derived under the same lock as revoke and expiry (Tasks 2, 3, 8, 9, 10).
12. **Expiry and cleanup** — expiry anchored to the linked purchase's immutable `reserved_at` (read from the purchase on every run, never stored separately), already-expired tokens rejected, cleanup deadline set at operation creation for every credential state, scrub window for superseded tokens (Tasks 1, 2, 15).
13. **Balance** — timestamped observations; failure is `unknown`, never zero (Task 15).
14. **Routes** — finance under `/api/v1/wallet/finance/access…` with noun paths; create returns 201; typed models everywhere; agent-PAT patterns anchored per segment (Tasks 12, 14).
15. **Switch and freeze** — calling keeps working with the switch off or the wallet frozen; buying is refused (Task 12).
16. **Duplicate intent** — a second identical access purchase on one mandate within ten minutes is refused like any purchase; documented (Task 9, 17).
17. **Old generations** — kept until their cleanup deadline; tools use only the active generation; runs created under an older token are not reachable through Agnes in release one (spec *Out of scope*).
18. **Release-one cut** — exactly the spec's *Release one*; Task 0 pins the Apify contract before code.

## Parallel build

- Wave 0: Task 0 (manual).
- Wave 1: Task 1, Task 2.
- Wave 2: Task 4, Task 6.
- Wave 3: Task 3, Task 5 (after Task 4; `_open_session` edits are sequential).
- Wave 4: Task 8.
- Wave 5: Task 7, Task 9, Task 11.
- Wave 6: Task 10, Task 15.
- Wave 7: Task 12.
- Wave 8: Task 13, then Task 14 (same registration files; integrator order 12 → 13 → 14).
- Wave 9: Task 16, then Task 17; Task 18 with Petr.
- Only Task 2 writes a migration. `app/main.py`, `src/audit_posture.py`, `src/audit_events.py`, the triple-surface map, smoke `COVERED_ROUTES`, the parity sweeps, `docs/api-reference.md`, the OpenAPI snapshot and `foundation_tools.py` are merge magnets for Tasks 3, 12, 13 and 14.
