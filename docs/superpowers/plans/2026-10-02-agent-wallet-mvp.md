# Agent Wallet MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An agent, in an interactive or headless run, buys an x402 service on Base Sepolia from company money within a Spending Mandate its user gave it, with no human approval, while finance controls allowances, merchants and freezes and sees every purchase.

**Architecture:** One operating wallet per instance, key in the vault, signing only validated EIP-3009 authorizations (ADR-0002). A user grants a Spending Mandate funded by their Spending Allowance; it is the whole authorization (ADR-0003). `WalletService.purchase` is the single entry point: the agent's `paid_fetch` tool reaches it through the sandbox relay; it fetches, validates the 402 terms, reserves inside one locking transaction, stores the signed authorization, sends, and returns the body (ADR-0005). A Wallet Purchase row is both evidence and reservation; only chain evidence settles or releases it, through a reconciler job (ADR-0004).

**Tech Stack:** FastAPI, SQLAlchemy 2 + Alembic (Postgres only), httpx via `src/net/ssrf_safe_client.py`, `eth-account` (EIP-712 signing; its `eth-abi` for call encoding), Typer CLI, worker `JobKind`, `connectors/llm` `StructuredExtractor`.

**Spec:** `docs/superpowers/specs/2026-10-02-agent-wallet-design.md` (decisions: `docs/adr/0002`–`0005`; numeric defaults in the spec's *Defaults*).

## Global Constraints

- Postgres-only app-state: models in `src/models/wallet.py`, one Alembic revision `0185_agent_wallet`, repo `src/repositories/wallet_pg.py` registered PG-only as `"wallet"`, reached only via `wallet_repo()`. On DuckDB every wallet route answers the typed `501 requires_postgres_backend`.
- No comments in added code. Why goes in the PR description.
- Money is `int` USDC atomic units (6 decimals) below the API boundary. The API takes and returns USD as decimal strings (`"0.25"`), converted only in `src/wallet/units.py`. No `float` in wallet code.
- Settings: `instance.yaml` keys under `wallet:` read with `get_value("wallet", key, default=...)` inside the function that uses them. Secrets: vault rows `wallet/operating_key`, `wallet/rpc_url`. No new environment variable, in the server or in the sandbox.
- Switches: `wallet` (new spending on/off) and `wallet_intent_check`, both `env_var=""`, `effect="live"`, editable, default off / on respectively. The `wallet` switch gates only **new spending authority** (creating mandates, purchases). Reconciliation, finance views, freezes and key provisioning keep working when it is off.
- Network: `base-sepolia` only (`eip155:84532`, USDC `0x036CbD53842c5426634e7929541eC2318f3dCF7e`). Mainnet is a follow-up plan. Scheme `exact` only. EIP-712 domain `name`/`version` are read from the token contract, never trusted from a 402 body.
- Allowance windows: UTC day and UTC calendar month; a purchase counts in the window it was reserved in.
- Purchase states and the only legal transitions: `reserved → signed | released | refused`, `signed → settled | released`. Every transition is a conditional `UPDATE … WHERE state = <from>`; zero rows updated means another writer won and the caller stops.
- Lock order for every writer touching these rows (reservation, freeze, revoke, key retirement, settlement): `wallets` → `wallet_allowances` → `spending_mandates` → `merchants` → `wallet_purchases`. No lock across HTTP or RPC.
- Financial tables (`wallet_purchases`, `wallet_journal`, `wallet_chain_events`) have no foreign keys to `users`, `agents` or chat sessions; history survives deletions.
- Outbound purchase requests: `build_async_client(https_only=True, follow_redirects=False)`, request body ≤ 1 MB, response read streaming and capped at 10 MB, payment headers ≤ 16 KB.
- Spending-authority writes (`mandates`, `allowances`, `key`, `rpc-url`, merchant status, freeze) are human-only: `require_human_credential` (Task 5; an interactive session or the person's own full-surface PAT, never an agent PAT, a restricted principal, a stack-surface credential or a broker-replayed sandbox identity) **and** the authority (`require_admin`, the WALLET grant, or being the Funding User). Wherever a later task says `require_session_token` for a wallet write, read `require_human_credential`. Never MCP.
- Every new route declares audit posture; every audit action is in `CATALOG`; every new endpoint is in the triple-surface map (`_COHORT` or `_EXEMPT`) and the smoke `COVERED_ROUTES`.
- Names from the glossary (Task 1) only: Agent Wallet, Spending Allowance, Spending Mandate, Wallet Purchase, Merchant, Settlement, Funding User.

## Review Focus

1. **Parallel purchases against one mandate or one user's allowance** (two runs of a standing mandate): settled plus outstanding never exceeds a limit. Task 6 `test_concurrent_reservations_never_exceed_limits`.
2. **A process dying at each step of a purchase** (after reserve, after sign, after send, before recording the response): no second authorization, nothing released while possibly paid, money resolved by the chain. Task 6 `test_stale_reserved_is_fenced`, Task 10 `test_crash_boundaries`, Task 11 `test_reconciler_settles_only_on_chain_evidence`.
3. **A 402 that disagrees** with the pinned network/asset, the merchant manifest's payee, or the agent's `max_amount`: refused before anything is signed. Task 10 `test_refuses_before_signing_when_terms_disagree`.
4. **One shared agent, two users' mandates:** a run spends only its own Funding User's mandate and allowance. Task 8 `test_shared_agent_spends_callers_mandate_only`.
5. **An agent trying to grant itself money:** mandate and allowance routes reached by an agent PAT, an agent session or broker replay fail with 403. Task 7 `test_agent_credentials_cannot_create_mandate`, Task 8 `test_responses_mandate_requires_human_session`.

---

### Task 1: Domain language, switches, settings, resource type

**Files:**
- Modify: `GLOSSARY.md` (new `## Agent Wallet` area after `## Artifacts`), `app/switches.py`, `app/auth/access.py`, `app/api/admin.py` (`_STATIC_EDITABLE_SECTIONS`, `_SECTION_BASELINE_EFFECT`, `_KNOWN_FIELDS`), `app/resource_types.py`, `docs/feature-flags.md`, `CONTRIBUTING.md`
- Test: `tests/test_wallet_switch.py`

**Interfaces:**
- Produces: `require_wallet_spending_enabled() -> None` (404 `{"kind": "wallet_disabled"}` when the `wallet` switch is off, modelled on `require_graph_enabled`); `wallet_intent_check_enabled() -> bool`; `ResourceType.WALLET = "wallet"` with the single resource id `"default"`; `wallet:` settings `authorization_validity_seconds` 120, `reserved_lease_seconds` 60, `duplicate_window_seconds` 600, `max_purchase_usd` "5", `request_timeout_seconds` 30, `low_balance_usd` "10", `unresolved_alert_minutes` 15, `intent_check_timeout_seconds` 15.

- [ ] **Step 1:** Add the glossary area through the `agnes-domain-language` skill. Entries (definition; _Avoid_):
  - **Agent Wallet**: the instance's operating wallet agents pay from. _Avoid_: account, purse, treasury (the company's own wallet outside Agnes).
  - **Spending Allowance**: a user's daily and monthly limit on what agents may spend on their behalf. _Avoid_: quota, budget (alone).
  - **Spending Mandate**: amount, task, expiry and optional per-purchase cap a user gives an agent or one run; the whole authorization to spend. _Avoid_: grant, approval, budget (alone).
  - **Funding User**: the human whose session a purchase runs in; their mandate and allowance pay. _Avoid_: payer (that is the wallet address on chain).
  - **Wallet Purchase**: one paid request, from reservation to settlement. _Avoid_: payment (alone), transaction (the on-chain record).
  - **Merchant**: an x402 service an agent paid, identified by origin, payee address and network. _Avoid_: provider, vendor, seller.
  - **Settlement**: the on-chain transfer that completes a Wallet Purchase, proven by its receipt. _Avoid_: confirmation.
- [ ] **Step 2: Write the failing tests:** `test_spending_dependency_404_when_switch_off` (call `require_wallet_spending_enabled()` directly, assert `HTTPException` 404 `wallet_disabled`; passes with the switch on), `test_wallet_switches_declared` (`wallet`: default False, editable, live, `env_var == ""`; `wallet_intent_check`: default True), `test_wallet_section_editable` (`"wallet"` in `_STATIC_EDITABLE_SECTIONS`, every key above in `_KNOWN_FIELDS["wallet"]`).
- [ ] **Step 3:** Implement the switches, section (`_SECTION_BASELINE_EFFECT["wallet"] = "live"`) and `ResourceType.WALLET` (family `SURFACE`, `list_blocks` → one block with item `default`).
- [ ] **Step 4:** Run `pytest tests/test_wallet_switch.py tests/test_switches.py tests/test_admin_configure_api.py -q` and `python3 scripts/verify_syncmap.py` → clean.
- [ ] **Step 5:** Add the `docs/feature-flags.md` rows and the CONTRIBUTING standing exemption ("spending-authority writes are human-only: never MCP, never reachable from a sandbox — ADR-0003"). Commit `feat(wallet): glossary, switches, settings and resource type`.

### Task 2: Schema and repository skeleton

**Files:**
- Create: `src/models/wallet.py`, `migrations/versions/0185_agent_wallet.py`, `src/repositories/wallet_pg.py`
- Modify: `src/models/__init__.py`, `src/repositories/__init__.py` (`_REGISTRY["wallet"]` PG only, `wallet_repo()`), `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_wallet_pg.py`

**Interfaces:**
- Produces tables (text uuid `id` PK, `created_at`/`updated_at` timestamptz; every enum column has a named check constraint, style of `src/models/agent_credentials.py`):
  - `wallets`: `address`, `network`, `chain_id`, `asset`, `status` (`active|frozen|retired`), `scan_cursor_block` bigint, `scan_cursor_hash`, `scan_halted_reason` nullable. Partial unique index: at most one `active|frozen` row.
  - `wallet_allowances`: `user_id` unique, `daily_atomic`, `monthly_atomic`, `frozen`, `set_by`.
  - `spending_mandates`: `wallet_id`, `funding_user_id`, `agent_id`, `session_id` nullable, `task`, `amount_atomic`, `period` (`none|monthly`), `per_purchase_cap_atomic` nullable, `expires_at`, `status` (`active|revoked|expired`), `revoked_by`. Partial unique index on `(agent_id, funding_user_id)` where `session_id IS NULL AND status='active'`.
  - `merchants`: `origin`, `pay_to`, `network`, `display_name`, `operator_claim`, `manifest` jsonb, `manifest_fetched_at`, `first_seen_agent_id`, `status` (`observed|blocked|promoted`), `status_reason`, `daily_atomic`/`monthly_atomic` nullable, `published_max_atomic` nullable. Unique `(origin, pay_to, network)`.
  - `wallet_purchases`: `wallet_id`, `mandate_id`, `merchant_id`, `funding_user_id`, `agent_id`, `session_id`, `turn_id`, `idempotency_key`, `method`, `url`, `request_headers` jsonb, `request_body` bytea (≤ 1 MB), `request_sha256` (over method, url, headers, body), `purpose`, `expected_deliverable`, `amount_atomic`, `state` (`reserved|signed|settled|released|refused`), `refusal`, `authorization` jsonb, `nonce` unique, `valid_before` timestamptz, `send_attempts` int, `merchant_claim` jsonb, `response_status`, `response_headers` jsonb, `response_body` bytea (kept when ≤ 1 MB, else null), `response_sha256`, `response_truncated` bool, `tx_hash`, `block_number`, `reserved_at`, `resolved_at`. Unique `(funding_user_id, idempotency_key)`. Indexes `(mandate_id, state)`, `(funding_user_id, reserved_at)`, `(merchant_id, reserved_at)`, `(state, reserved_at)`.
  - `wallet_chain_events`: `chain_id`, `tx_hash`, `log_index`, `block_number`, `block_hash`, `kind` (`transfer_in|transfer_out|authorization_used|authorization_canceled`), `counterparty`, `amount_atomic`, `nonce`, `purchase_id` nullable. Unique `(chain_id, tx_hash, log_index)`.
  - `wallet_journal`: `entry_group`, `account` (`wallet:<id>`, `merchant:<id>`, `funding`, `unexplained`), `amount_atomic` signed, `purchase_id` nullable, `chain_event_id` nullable, `kind` (`topup|purchase|outflow_unexplained`), `occurred_at`. Unique `(chain_event_id, account)`.
  - `wallet_notices`: `dedupe_key` unique, `kind`, `recipients` jsonb, `payload` jsonb, `delivered_at`.
- Produces repo methods: `get_active_wallet() -> dict | None`, `wallets_to_scan() -> list[dict]` (non-retired, plus retired with `signed` purchases), `create_wallet(address, network, asset) -> dict` (retires the previous one in the same transaction), `set_wallet_status(wallet_id, status)`, `upsert_allowance(user_id, daily_atomic, monthly_atomic, frozen, set_by) -> dict`, `get_allowance(user_id)`, `create_mandate(**fields) -> dict`, `get_mandate(id)`, `find_active_mandate(agent_id, session_id, funding_user_id, now) -> dict | None` (session-bound first, then standing; never another user's), `list_mandates(**filters)`, `revoke_mandate(id, by) -> bool`, `upsert_merchant(origin, pay_to, network, agent_id) -> tuple[dict, bool]`, `set_merchant_status(id, status, reason, daily_atomic, monthly_atomic)`, `append_journal(entries) -> str` (raises `UnbalancedJournal` unless amounts sum to 0), `enqueue_notice(dedupe_key, kind, recipients, payload) -> bool`.

- [ ] **Step 1: Write the failing tests:** `test_append_journal_rejects_unbalanced_group`, `test_find_active_mandate_prefers_session_and_respects_funding_user`, `test_find_active_mandate_ignores_expired_and_revoked`, `test_one_standing_mandate_per_agent_and_user`, `test_upsert_merchant_reports_first_sight_once`, `test_create_wallet_retires_previous`, `test_retired_wallet_with_signed_purchase_is_still_scanned`, `test_enqueue_notice_dedupes`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Write models, revision (true-inverse downgrade), repo, registration.
- [ ] **Step 4:** Run `pytest tests/db_pg/test_wallet_pg.py tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): schema and repository`.

### Task 3: x402 protocol, units, network (pure)

**Files:**
- Create: `src/wallet/__init__.py`, `src/wallet/units.py`, `src/wallet/networks.py`, `src/wallet/x402.py`, `src/wallet/refusals.py`
- Modify: `pyproject.toml` (`eth-account` in the `server` extra), `uv.lock`
- Test: `tests/wallet/test_x402.py`, `tests/wallet/test_units.py`

**Interfaces:**
- Produces:
  - `usd_to_atomic(value: str | Decimal) -> int` (rejects > 6 decimals, ≤ 0), `atomic_to_usd(value: int) -> str`.
  - `Network(key, caip2, chain_id, usdc, v1_name)`; `BASE_SEPOLIA: Network`; `network_for(key: str) -> Network` (only `base-sepolia`).
  - `class Refusal(StrEnum)`: `wallet_disabled, wallet_frozen, wallet_not_configured, no_active_mandate, mandate_exhausted, allowance_missing, allowance_daily_exhausted, allowance_monthly_exhausted, user_frozen, merchant_blocked, merchant_budget_exhausted, over_purchase_cap, over_instance_ceiling, over_max_amount, unsupported_terms, payee_mismatch, purchase_in_flight, duplicate_intent, intent_rejected, intent_check_unavailable, request_too_large, idempotency_conflict`. `class WalletRefused(Exception)` with `code: Refusal`, `detail: str`.
  - `PaymentRequirement(version, scheme, network, asset, pay_to, amount, max_timeout_s, resource, extra)`, `TransferAuthorization(from_addr, to, value, valid_after, valid_before, nonce)`, `MerchantClaim(success, tx_hash, network, payer, error)` — frozen dataclasses.
  - `parse_payment_required(headers, body: bytes) -> list[PaymentRequirement]` (v2 base64 `PAYMENT-REQUIRED` first, else v1 body `accepts[]` with `maxAmountRequired`, legacy network name via `Network.v1_name`; amount must be a positive integer string).
  - `select_requirement(reqs, network: Network) -> PaymentRequirement` (`exact`, matching CAIP-2, asset == `network.usdc` case-insensitively, else `unsupported_terms`).
  - `new_authorization(req, from_addr, now: int, validity_s: int) -> TransferAuthorization` (`valid_after = now - 5`, `valid_before = now + min(validity_s, req.max_timeout_s)`, random 32-byte nonce).
  - `typed_data(auth, token_name, token_version, network) -> dict`; `payment_header(req, auth, signature) -> tuple[str, str]` (`PAYMENT-SIGNATURE` v2 / `X-PAYMENT` v1); `parse_merchant_claim(headers) -> MerchantClaim | None` (malformed → `None`).

- [ ] **Step 1: Write the failing tests:** `test_parses_v2_header_and_v1_body` (fixtures shaped like the x402 spec examples), `test_rejects_non_integer_or_zero_amount`, `test_select_refuses_other_network_asset_or_scheme`, `test_authorization_validity_is_min_of_config_and_merchant`, `test_typed_data_signature_recovers_signer` (`Account.sign_typed_data` then recover), `test_payment_header_roundtrip_v1_v2`, `test_malformed_claim_is_none`, `test_usd_conversion_rejects_seven_decimals_and_non_positive`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; add the dependency; `uv lock`. **Step 4:** `pytest tests/wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): x402 protocol primitives`.

### Task 4: Chain client and signer

**Files:**
- Create: `src/wallet/chain.py`, `src/wallet/signer.py`
- Test: `tests/wallet/test_chain.py`, `tests/wallet/test_signer.py`

**Interfaces:**
- Consumes: Task 3; `system_secrets_repo()`.
- Produces:
  - `ChainClient(rpc_url: str, transport: httpx.BaseTransport | None = None)`: `token_domain(asset) -> tuple[str, str]`, `balance_of(asset, address) -> int`, `chain_id() -> int`, `finalized_block() -> Block` (`eth_getBlockByNumber("finalized")`; `Block(number, hash, parent_hash, timestamp)`), `block(number) -> Block`, `events(asset, address, from_block, to_block) -> list[ChainEvent]` (`eth_getLogs` for `Transfer` in and out of `address` and `AuthorizationUsed`/`AuthorizationCanceled` for `address` as authorizer; each with `tx_hash, log_index, block_number, block_hash`), `receipt_ok(tx_hash) -> bool`. JSON-RPC over the SSRF-safe sync client; encoding/decoding with `eth_abi`.
  - `chain_client() -> ChainClient` (vault `wallet/rpc_url` read per call; absent → `WalletRefused(wallet_not_configured)`).
  - `PaymentSigner` protocol (`address`, `sign_authorization(auth, token_name, token_version, network) -> str`); `operating_signer() -> PaymentSigner` (vault key per call; refuses a foreign `from_addr` or a `value` above `max_purchase_usd`).

- [ ] **Step 1: Write the failing tests** with `httpx.MockTransport`: `test_token_domain_decodes`, `test_finalized_block_uses_finalized_tag`, `test_events_decode_all_four_kinds_with_log_index`, `test_signer_refuses_foreign_from_address`, `test_signer_refuses_over_ceiling`, `test_signer_missing_key_is_not_configured`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): chain client and operating signer`.

### Task 5: Key and RPC provisioning (admin, write-only)

**Files:**
- Create: `app/api/admin_wallet_secrets.py`, `cli/commands/wallet_admin.py` (`agnes admin wallet`)
- Modify: `app/main.py`, `cli/commands/admin.py` (mount), `src/audit_events.py`, `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`, credential provisioning), smoke `COVERED_ROUTES`
- Test: `tests/test_admin_wallet_secrets.py`

**Interfaces:**
- Produces (writes `require_session_token` + `require_admin`, the read `require_admin`; shape of `app/api/admin_slack_secrets.py`; audited with `log_safe(params={})`):
  - `PUT /api/admin/wallet/key` `{private_key}` → vault row + `create_wallet` for the derived address, 200 `{address, network}` (`wallet.key.set`).
  - `DELETE /api/admin/wallet/key` → wallet `retired`, vault row deleted, 204 (`wallet.key.delete`); outstanding purchases stay and are reconciled.
  - `PUT /api/admin/wallet/rpc-url` `{url}` → 204 (`wallet.rpc.set`).
  - `GET /api/admin/wallet/secrets` → `{key: bool, rpc_url: bool, address}` (`wallet.secrets.read`).
- CLI: `agnes admin wallet key set` (hidden prompt), `key generate` (local `Account.create()`, prints address and key once with a backup warning, then uploads), `rpc set` (hidden prompt), `secrets`.

- [ ] **Step 1: Write the failing tests:** `test_put_key_returns_address_never_key`, `test_get_secrets_presence_only`, `test_non_admin_forbidden`, `test_admin_pat_forbidden_for_writes`, `test_vault_key_missing_is_409`, `test_replacing_key_retires_previous_wallet_but_keeps_it_scanned`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_admin_wallet_secrets.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): write-only key and RPC provisioning`.

### Task 6: Purchase state machine and reservation

**Files:**
- Create: `src/wallet/limits.py`
- Modify: `src/repositories/wallet_pg.py`
- Test: `tests/wallet/test_limits.py`, `tests/db_pg/test_wallet_reservation_pg.py`

**Interfaces:**
- Produces:
  - `Usage(settled: int, outstanding: int)`, `LimitCheck(name: Refusal, limit: int, usage: Usage)`; `first_violation(amount, checks) -> Refusal | None` (pure; `settled + outstanding + amount > limit`).
  - `reserve_purchase(*, wallet_id, mandate_id, merchant_id, funding_user_id, idempotency_key, amount, fields, now, settings) -> dict` — one transaction in the global lock order. If `(funding_user_id, idempotency_key)` exists, returns that row unchanged when its `request_sha256` matches and refuses `idempotency_conflict` otherwise. Else re-checks inside the locks: wallet `active`, allowance present and not frozen, mandate `active` and unexpired and bound to this `funding_user_id`, merchant not `blocked`; refuses `purchase_in_flight` if the mandate has a `reserved` row; `duplicate_intent` if the same `request_sha256` is `reserved|signed|settled` on this mandate within `duplicate_window_seconds`; then `first_violation` over mandate (whole amount, or the current UTC month for `monthly`), allowance day and month, promoted merchant day and month, per-purchase cap (mandate's, else merchant's published), `max_purchase_usd`. Inserts `reserved`.
  - `mark_signed(purchase_id, signer_address, authorization, nonce, valid_before) -> bool` — under the same lock order re-checks wallet `active` with `address == signer_address`, mandate `active`, allowance not frozen, merchant not blocked; any failure moves the row to `released` with the reason and returns False, so nothing signed after a revoke, freeze, block or key retirement is ever stored or sent, `record_send(purchase_id, response_status, response_headers, response_body, response_sha256, truncated, claim) -> None` (state unchanged; body kept only when ≤ 1 MB), `mark_settled(purchase_id, chain_event_id, tx_hash, block_number) -> bool` (with the journal group, one transaction), `mark_released(purchase_id, reason) -> bool`, `mark_refused(purchase_id, refusal) -> bool`, `release_stale_reserved(now, lease_s) -> int`, `signed_purchases(wallet_id) -> list[dict]`, `usage_for(**scope) -> Usage`. Each `mark_*` is a conditional transition and returns whether it won.

- [ ] **Step 1: Write the failing tests:** pure `test_first_violation_boundaries` (exactly at limit passes, one atomic unit over fails); PG `test_concurrent_reservations_never_exceed_limits` (20 threads, 1 USD each, 5 USD mandate and a 3 USD daily allowance: settle each winner in turn; total settled ≤ 3 USD and no two `reserved` at once), `test_idempotency_key_returns_existing_row`, `test_idempotency_key_with_different_request_conflicts`, `test_mark_signed_after_revoke_or_retire_releases`, `test_illegal_transitions_lose` (`mark_settled` after `mark_released` returns False and changes nothing), `test_stale_reserved_is_fenced` (release a stale `reserved`, then `mark_signed` on it returns False), `test_outstanding_counts_in_reservation_window` (a `signed` purchase reserved 23:59 UTC counts that day only), `test_monthly_standing_mandate_resets_next_month`, `test_promoted_merchant_budget_enforced`, `test_duplicate_intent_refused`, `test_frozen_user_and_blocked_merchant_rechecked_under_lock`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/wallet/test_limits.py tests/db_pg/test_wallet_reservation_pg.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchase state machine and atomic reservation`.

### Task 7: Allowances and mandates (human-only authority)

**Files:**
- Create: `app/api/wallet_mandates.py`, `cli/commands/wallet.py` (`agnes wallet`, registered in `cli/main.py`)
- Modify: `app/main.py`, `cli/commands/wallet_admin.py`, audit/posture/triple-surface/smoke registrations
- Test: `tests/test_wallet_mandates.py`

**Interfaces:**
- Produces:
  - `PUT /api/admin/wallet/allowances/{user_id}` `{daily_usd, monthly_usd, frozen}` — `require_session_token` + WALLET grant (`wallet.allowance.set`). `GET /api/admin/wallet/allowances` (`wallet.allowance.read`).
  - `POST /api/v1/wallet/mandates` `{agent_id, session_id?, amount_usd, period, task, expires_at, per_purchase_cap_usd?}` — `require_session_token` + `require_wallet_spending_enabled`; the caller is the Funding User, must hold an allowance and be able to run the agent; a `session_id` must be the caller's own session of that agent (`wallet.mandate.create`).
  - `GET /api/v1/wallet/mandates` (own; all with WALLET grant) (`wallet.mandate.read`); `DELETE /api/v1/wallet/mandates/{id}` — `require_session_token`, the Funding User or a WALLET grant holder (`wallet.mandate.revoke`).
  - CLI: `agnes wallet mandate create|list|revoke`, `agnes admin wallet allowance set|list`.
  - `create_mandate_for(funding_user: dict, spec: MandateSpec, agent_id: str, session_id: str | None) -> dict` in `src/wallet/mandates.py`, used by the route and by Task 8.

- [ ] **Step 1: Write the failing tests:** `test_create_mandate_requires_allowance`, `test_create_mandate_for_agent_caller_cannot_run_is_403`, `test_session_must_belong_to_caller`, `test_agent_credentials_cannot_create_mandate` (agent PAT, agent-session JWT, admin PAT → 403; same for allowance writes), `test_broker_replay_refuses_mandate_routes` (create and revoke via `/api/broker/agnes-api` → `interactive_session_required`), `test_revoke_by_funding_user_and_by_finance_only`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_wallet_mandates.py tests/test_cli_api_parity.py tests/test_route_auth_guard.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): spending allowances and mandates`.

### Task 8: Binding a mandate to a run

**Files:**
- Create: `src/wallet/funding.py`
- Modify: `app/api/agent_runtime.py` (`AgentResponseRequest.mandate`), `app/worker/kinds.py` (`_run_agent_response` payload), `app/chat/headless.py` (`run_one_shot` accepts `mandate_spec`)
- Test: `tests/test_wallet_run_binding.py`

**Interfaces:**
- Consumes: `create_mandate_for` (Task 7).
- Produces:
  - `funding_user_id_for_session(session_id: str) -> str` — the user the chat session belongs to (owner of an interactive session; the user a headless run was started for, i.e. the `user_email` passed to `run_one_shot`, for schedules and triggers their owner).
  - `AgentResponseRequest.mandate: MandateSpec | None` (`{amount_usd, task, per_purchase_cap_usd?}`). When present, the request is refused unless the credential is a human session token (the check `require_session_token` performs, applied inline only in this case; ordinary `/responses` calls keep accepting PATs). The spec travels in the job payload; `run_one_shot` creates the session-bound mandate **after the session exists and before `send_user_message`**, expiring at run timeout + 1 h. A retried job with the same idempotency key does not create a second mandate.

- [ ] **Step 1: Write the failing tests:** `test_responses_mandate_requires_human_session` (PAT and agent PAT with `mandate` → 403; without `mandate` → accepted), `test_background_run_binds_mandate_before_first_turn`, `test_job_retry_does_not_duplicate_mandate`, `test_shared_agent_spends_callers_mandate_only` (two users each give a standing mandate to one agent; a run in user A's session resolves A's mandate, never B's).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_wallet_run_binding.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): bind a mandate to a run`.

### Task 9: Merchant manifests and intent check

**Files:**
- Create: `src/wallet/merchants.py`, `src/wallet/intent.py`
- Test: `tests/wallet/test_merchants.py`, `tests/wallet/test_intent.py`

**Interfaces:**
- Produces:
  - `fetch_manifest(origin) -> dict | None` (`{origin}/.well-known/x402`, then `{origin}/agent.json`; SSRF-safe, https, 256 KB, 5 s).
  - `manifest_facts(manifest, network) -> ManifestFacts(pay_to, operator, display_name, max_per_call_atomic)` (missing fields `None`).
  - `check_payee(req, facts) -> None` (`payee_mismatch` only when the manifest names a different payee).
  - `check_intent(task, purpose, expected_deliverable, merchant, req, url) -> None` — runs only when `wallet_intent_check_enabled()`; `StructuredExtractor.extract_json` with schema `{consistent: bool, reason: str}`, `timeout_s=intent_check_timeout_seconds`, merchant text declared untrusted in `system`; `consistent=false` → `intent_rejected` with the reason; provider error or LLM not configured → `intent_check_unavailable`. The call is recorded in the `llm_calls` ledger with purpose `wallet_intent_check` and the purchase's agent/user/session/turn.

- [ ] **Step 1: Write the failing tests:** `test_manifest_payee_mismatch_refused`, `test_missing_manifest_is_not_a_refusal`, `test_manifest_size_cap`, `test_intent_rejected_carries_reason`, `test_intent_unavailable_fails_closed`, `test_intent_switch_off_skips_llm`, `test_intent_call_recorded_in_ledger`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/wallet -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): merchant manifests and intent check`.

### Task 10: WalletService.purchase

**Files:**
- Create: `src/wallet/service.py`, `tests/wallet/fake_merchant.py` (ASGI x402 v1/v2 merchant with scripted outcomes), `tests/wallet/fake_chain.py`
- Test: `tests/db_pg/test_wallet_service_pg.py`

**Interfaces:**
- Consumes: Tasks 3, 4, 6, 9; `read_turn(session_id)` (`app/chat/turn_context.py`) with the broker's started-before rule for `turn_id`.
- Produces:
  - `Spender(agent_id, session_id, funding_user_id)`, `PurchaseRequest(url, method, body, headers, max_amount_usd, purpose, expected_deliverable, idempotency_key)`, `PurchaseOutcome(paid, purchase_id, amount_usd, merchant, status, headers, body, truncated, state)`.
  - `WalletService.purchase(spender, req) -> PurchaseOutcome`; `WalletService.status(spender) -> dict` (`mandate_id, task, remaining_usd, outstanding_usd, recent`).
- Flow (each refusal is a `WalletRefused` the agent can act on):
  1. `wallet` switch on, active wallet, `find_active_mandate` for the Spender.
  2. If `(funding_user, idempotency_key)` has a purchase (looked up before and independently of today's mandate): a different request fingerprint → `idempotency_conflict`; `signed` → step 8, re-sending the **stored** request with the stored authorization; `settled`/`released` → the stored response, or `{state, response_available: false}` when it was not kept (never re-executed); `reserved` → `purchase_in_flight`.
  3. First request (agent headers `authorization`, `cookie`, `payment-signature`, `x-payment` dropped; body ≤ 1 MB). Non-402 → return unpaid.
  4. `parse_payment_required`, `select_requirement`, `amount <= max_amount` else `over_max_amount`.
  5. `upsert_merchant` (first sight → notice `merchant.new`), `fetch_manifest` on first sight or when older than a day, `check_payee`, `check_intent`.
  6. `reserve_purchase`.
  7. `token_domain`, `new_authorization`, `sign_authorization`, `mark_signed` with the signer's address (False → stop, never send).
  8. Send with `payment_header`; on timeout, connection error, 5xx or 402, re-send the same header up to 3 times while before `valid_before`. `record_send` with what came back. The purchase stays `signed`; the reconciler settles or releases it.
  9. Return the body (streamed, capped at 10 MB, `truncated` flagged) with `state`.

- [ ] **Step 1: Write the failing tests:** `test_happy_path_returns_body_and_stays_signed_until_chain`, `test_non_402_returns_unpaid`, `test_refuses_before_signing_when_terms_disagree` (wrong network, wrong asset, manifest payee mismatch, amount over max: the fake signer is never called), `test_timeout_retries_same_authorization` (one nonce, `send_attempts == 3`), `test_retry_by_idempotency_key_resends_stored_request_and_authorization`, `test_retry_with_changed_request_conflicts`, `test_terminal_retry_never_reexecutes`, `test_crash_boundaries` (simulate a crash after reserve, after sign, after send: no second authorization, reserved rows fenced, signed rows left for the chain), `test_redirect_returned_not_followed`, `test_agent_payment_headers_stripped`, `test_response_over_cap_truncated_and_flagged`, `test_blocked_merchant_refused`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/db_pg/test_wallet_service_pg.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): purchase flow`.

### Task 11: Reconciler and notices

**Files:**
- Create: `app/worker/kinds_wallet_reconcile.py`, `src/wallet/notices.py`
- Modify: `app/worker/kinds.py` (`JobKind(name="wallet-reconcile", lane=LIGHT_LANE, retry_in_seconds=None)`), `services/scheduler/__main__.py` (`every 1m` when `use_pg()`, independent of the switch; idempotency key `wallet-reconcile`), `src/audit_posture.py` `JOB_POSTURE`
- Test: `tests/db_pg/test_wallet_reconcile_pg.py`

**Interfaces:**
- Produces `reconcile_once(now: datetime, chain: ChainClient) -> ReconcileReport`, per wallet from `wallets_to_scan()`:
  1. `release_stale_reserved`.
  2. Check `chain_id()` equals the wallet's and `block(scan_cursor_block).hash == scan_cursor_hash`; on disagreement set `scan_halted_reason`, notify finance and stop for this wallet (fail closed, nothing released). Then `finalized_block()`; `events` from `scan_cursor_block + 1` to it; in **one** transaction insert `wallet_chain_events`, write the journal rows of step 4 for them, and advance the cursor and its hash (re-runs are no-ops by the unique keys).
  3. For each `signed` purchase: an `authorization_used` event for its nonce whose transaction also has the matching `transfer_out` (amount, payee) and `receipt_ok` → `mark_settled`; a matching `authorization_canceled` → `mark_released` + notice `purchase.canceled`; no event and the cursor covers a finalized block with `timestamp > valid_before` → `mark_released`; otherwise unchanged, and notice `purchase.unresolved` past `unresolved_alert_minutes`.
  4. (inside step 2's transaction) `transfer_in` → journal `topup` + notice `wallet.topup`; `transfer_out` whose transaction has no `authorization_used` for one of our nonces → journal `outflow_unexplained` + notice `wallet.outflow_unexplained`.
  5. `balance_of` below `low_balance_usd` → notice per UTC day; allowance usage crossing 80% / 100% → notice to the user per window.
  6. Deliver notices: `publish_notification` and `send_user_email` to WALLET grant holders (members of granted groups) and, for allowance notices, the user.

- [ ] **Step 1: Write the failing tests:** `test_reconciler_settles_only_on_chain_evidence` (merchant claim alone → still `signed`; event + transfer + ok receipt → `settled`), `test_cancellation_releases_and_alerts`, `test_release_uses_chain_time_not_wall_clock`, `test_chain_id_or_cursor_hash_mismatch_halts_scan`, `test_crash_after_ingest_cannot_skip_journal`, `test_rescan_is_idempotent` (same block range twice → same rows and journal), `test_incoming_transfer_records_topup_once`, `test_unexplained_outflow_alerts`, `test_runs_with_switch_off`, `test_notices_go_to_wallet_grant_holders`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/db_pg/test_wallet_reconcile_pg.py tests/test_audit_nonhttp_posture.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): reconciler and finance notices`.

### Task 12: Agent surface (`paid_fetch`, `wallet_status`)

**Files:**
- Create: `app/api/wallet_purchases.py`
- Modify: `app/chat/runner.py` (`_wallet_mcp_server()` beside `_delegation_mcp_server()`, registered the same way at the `mcp_servers` merge; a new exact-name predicate `_mandate_authorized_tool(name) -> bool` for `mcp__agnes-wallet__paid_fetch` and `mcp__agnes-wallet__wallet_status`, used by both `_check_mcp_tool` and `_tool_runs_ungated`, after workspace-policy denials), `app/main.py`, posture, triple-surface `_EXEMPT` (sandbox-only tool route, as `/delegate`), smoke
- Test: `tests/test_wallet_purchases_api.py`, `tests/test_runner_wallet_tools.py`

**Interfaces:**
- Consumes: `WalletService`, the caller resolution of `require_delegating_session` (`app/api/agent_delegation.py:73`), `funding_user_id_for_session`.
- Produces:
  - `POST /api/v1/wallet/purchases` `{url, method, body_base64?, headers?, max_amount_usd, purpose, expected_deliverable, idempotency_key}` → 200 `PurchaseOutcome` as JSON (`body_base64`); every refusal → 402 `{error: <Refusal>, detail}`. Audit `wallet.purchase`. Requires an agent session; a plain session principal without an agent → 403.
  - `GET /api/v1/wallet/status` → `WalletService.status` (`wallet.status.read`).
  - Tools `paid_fetch(url, method, max_amount_usd, purpose, expected_deliverable, body?, headers?, idempotency_key?)` (the tool mints a uuid key when none is given and returns it, so the agent can retry by it) and `wallet_status()`, always registered when the SDK supports in-process MCP servers; they return JSON text and never raise. Descriptions: try a merchant's free preview or price probe first where offered; a refusal names the reason so the agent can pick another path.
  - The kai engine runtime gets no wallet tools in this plan.

- [ ] **Step 1: Write the failing tests:** `test_purchase_route_resolves_spender_and_funding_user`, `test_plain_session_principal_is_403`, `test_refusal_is_402_with_code`, `test_switch_off_refuses_with_wallet_disabled`, `test_wallet_tools_run_ungated_through_real_gate` (call `ApprovalGate.check` for both tool names: allowed without a card; a workspace-policy denial still denies), `test_fail_closed_wrapper_allows_wallet_tools`, `test_headless_run_can_purchase` (`run_one_shot` with a mandate against the fake merchant and fake chain: no approval card, purchase `signed`, then `settled` after `reconcile_once`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_wallet_purchases_api.py tests/test_runner_wallet_tools.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): paid_fetch tool for agents`.

### Task 13: Finance surface (API, CLI, read-only MCP)

**Files:**
- Create: `app/api/admin_wallet.py`
- Modify: `cli/commands/wallet_admin.py`, `app/api/mcp/foundation_tools.py` (`wallet_overview`, `wallet_purchases`, read-only, WALLET grant), `FOUNDATION_TOOL_NAMES`, `MCP_TOOL_POSTURE`, triple-surface `_COHORT`, smoke
- Test: `tests/test_admin_wallet_api.py`

**Interfaces:**
- Produces (WALLET grant; not gated by the `wallet` switch):
  - `GET /api/admin/wallet` → `{address, network, status, balance_usd, outstanding_usd, settled_today_usd, settled_month_usd, signed_count, scan_cursor_block}`.
  - `GET /api/admin/wallet/purchases?user_id&agent_id&merchant_id&mandate_id&state&since&limit&format=json|csv` (CSV columns: reserved_at, funding user, agent, session, turn, merchant, url, purpose, amount_usd, state, tx_hash, response_status).
  - `GET /api/admin/wallet/merchants`, `PATCH /api/admin/wallet/merchants/{id}` `{status, reason, daily_usd?, monthly_usd?}` — `require_session_token` (`wallet.merchant.update`).
  - `POST /api/admin/wallet/freeze`, `POST /api/admin/wallet/unfreeze` — `require_session_token` (`wallet.freeze`, `wallet.unfreeze`), taking the wallet lock first.
  - CLI `agnes admin wallet overview|purchases [--csv]|merchants|merchant block|merchant promote|freeze|unfreeze`.
- [ ] **Step 1: Write the failing tests:** `test_overview_separates_settled_and_outstanding`, `test_purchases_csv_attribution_columns`, `test_block_merchant_refuses_next_purchase`, `test_freeze_refuses_new_purchases_and_unfreeze_restores`, `test_finance_views_work_with_switch_off`, `test_non_grant_holder_forbidden`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `pytest tests/test_admin_wallet_api.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(wallet): finance overview, merchants and freeze`.

### Task 14: Documentation and release hygiene

**Files:**
- Create: `app/user_docs/agent-wallet.md` (`requires: wallet`), `changelog.d/agent-wallet.md` (`### Added`, experimental, off by default)
- Modify: `docs/on-prem-deployment.md` Appendix A (the Base JSON-RPC endpoint; merchants agents choose, contacted from the API server — both only when used), `docs/api-reference.md`, `config/instance.yaml.example` (`wallet:` section)

- [ ] **Step 1:** Write the user page: finance (key, RPC, allowances, top-up address, notices, freeze, what a key leak means), users (`agnes wallet mandate create`, `mandate` on `/responses`), agents (`paid_fetch`, refusal codes, retry by `idempotency_key`), testnet only. Name pages by path, never by screen position.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` and `pytest tests/test_user_docs.py tests/test_changelog_integrity.py tests/test_document_links.py tests/test_api_docs_coverage.py -q` → PASS.
- [ ] **Step 3:** `source .venv/bin/activate`, then `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q` and the fast lane → PASS, or failures reproduced on a detached `origin/main` worktree and listed in the PR.
- [ ] **Step 4:** Commit `docs(wallet): user guide, on-prem egress, changelog`.

### Task 15: Testnet acceptance (manual, with finance)

Run on the local stack (`agnes-dev` launch config); record results in the PR.

- [ ] Finance: `agnes admin wallet key generate`, `agnes admin wallet rpc set` (a Base Sepolia RPC), fund the address from a Base Sepolia USDC faucet, receive the top-up notice.
- [ ] Set an allowance for a test user; `POST /api/v1/agents/{slug}/responses` with `background: true` and `mandate: {amount_usd: "1", task: "fetch one paid sample from <testnet x402 merchant>"}` from a signed-in session.
- [ ] Verify: purchase `signed` then `settled` within a few minutes, the tx on the Base Sepolia explorer, CSV row complete, an identical request refused `duplicate_intent`, blocked merchant → `merchant_blocked`, freeze → `wallet_frozen`, network cut mid-purchase → resolved by the reconciler, switch off → no new purchases but the overview and reconciliation still work.

## Follow-up plans (not in this one)

1. **Prepaid merchant tokens** (Apify): purchase lots, token in the vault, injected server-side, consumption against the mandate, expiry write-off.
2. **Passing part of a mandate to a sub-run or a new agent** (the Apify scenario); its own ADR, since agent creation is human-only today.
3. **Finance page** in the React SPA (`"legacy": false`).
4. **Mainnet**: legal review, load tests from Review Focus at scale, `base` network entry, small balances.
5. **Physical goods and a data-disclosure scope** on the mandate, enforced in the egress gateway.

## Addendum (2026-10-02): every spender is an agent with a mandate

The product owner wants three more ways to spend, tested on the dev instance: an Agnes agent given a budget in the agent builder, a coding agent on a desktop (Claude Code) buying through Agnes from the CLI or MCP, and an agent buying through a dedicated "payment agent". One rule covers all three: **whoever spends is an Agnes agent holding a Spending Mandate**. A desktop agent is an Agnes agent profile used through its agent PAT; a payment agent is an agent other agents delegate to. No new authorization concept.

### Task 12b: Agent PAT purchases and CLI

**Files:** `app/auth/pat_resolver.py` (agent-PAT exception), `app/api/wallet_purchases.py`, `src/wallet/service.py` (`Spender.session_id: str | None`), `cli/commands/wallet.py` (`agnes wallet buy`, `agnes wallet status`), triple-surface entries (CLI cohort; MCP exempt with reason "agent-PAT MCP transport not supported yet — CLI is the desktop path"); tests `tests/db_pg/test_wallet_agent_pat.py`, CLI tests.

- An agent PAT may call exactly `POST /api/v1/wallet/purchases` and `GET /api/v1/wallet/status` — an exact method+path exception, not a prefix; sibling paths (`/api/v1/wallet/purchasesX`, mandates, allowances, finance) stay refused.
- For an agent PAT the Spender is `(agent_id from the authenticated PAT claims, session_id None, funding_user_id = the agent's CURRENT owner)`, after validating the token row, its agent and that the agent still exists and is not a system agent (system-agent PATs → 403 `wallet_system_agent`). The standing mandate of (agent, owner) pays. A plain user PAT or browser session still cannot buy (403 `wallet_requires_agent`).
- `agnes wallet buy <url> --max-usd X --purpose "…" --expect "…" [--method] [--data] [--header k:v] [--idempotency-key] [--json]` and `agnes wallet status [--json]` call the routes with the configured credential; refusals print code and detail and exit non-zero.
- Remote MCP is out of scope: the MCP transports do not accept agent PATs, and widening them is a separate decision. Desktop agents use the CLI.
- Tests: agent PAT buys against its standing mandate; revoked and expired agent PAT refused; agent PAT refused on mandates/allowances/finance/admin and on a sibling path; user PAT 403; system-agent PAT 403; delegation with three distinct identities (caller C, A's owner, P's owner): A's session delegates to P, the child session pays from C's standing mandate on P; with no C mandate on P the purchase is refused even though C has a mandate on A.

### Task 12c: Spending section in the agent builder

**Files:** `app/web/templates/agents.html` (Jinja; the page is not migrated), its route context, tests in `tests/test_agents_page_wallet.py`.

- A "Spending" section (after Capabilities) shown only when the `wallet` switch is on: the current user's standing mandate on this agent (amount, period none/monthly, expiry, optional per-purchase cap, task) with create and revoke through the existing `/api/v1/wallet/mandates` routes, plus the user's allowance remaining. The copy says it is USD spending (not the model token budget), that the current user pays from their own allowance, and that this agent's agent PATs can spend it. Design-system tokens only, no inline styles beyond the page's `head_extra`, sanitized rendering.
- No section and no request when the switch is off.

### Task 12d: Guidance for desktop agents

- If the analyst workspace template ships skills or commands (`cli/templates/`), add a short `agnes-wallet` guide describing when and how to buy (`agnes wallet buy`, probe/preview first, retry by idempotency key, refusal codes). Otherwise put the same guidance in `agnes wallet buy --help`, and say so.
