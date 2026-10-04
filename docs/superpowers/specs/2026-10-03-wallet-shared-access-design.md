# Shared purchased access — design

Status: proposed. Builds on the Agent Wallet (ADR-0002–0005), decisions taken
with the product owner on 2026-10-02, and the design review of 2026-10-03.
Decision record: [ADR-0011](../../adr/0011-purchased-access-as-mcp-source.md).
Plan: `docs/superpowers/plans/2026-10-04-wallet-shared-access.md`.

## Problem

An agent can pay per call, but many merchants sell **access**: a prepaid
token, an API key or credits. Apify sells a prepaid bearer token
(`GET https://agi.apify.com/protocols/x402/prepaid-tokens?amount=N&currency=usd`,
minimum 1 USD, paid in USDC on Base mainnet, valid 14 days, unused balance
non-refundable; the response carries `token`, `remainingBalanceUsd` and
`expiresAt`; usable as a bearer token on `api.apify.com` and on its MCP
server `mcp.apify.com`; balance at `https://agi.apify.com/prepaid-tokens/balance`
with the same bearer). Today a purchase returns the merchant's response to the
agent, so the token would land in the agent's context, and nothing lets other
agents or people reuse what was bought or shows who used it.

## Decisions (product owner, binding)

1. Any agent that bought access under its Spending Mandate may decide itself,
   following its instructions, to offer it to others. No back-office agent and
   no finance approval step.
2. Sharing is capped by the reach of the human the agent serves (the Funding
   User): only that person, a group that person belongs to, or everyone.
3. First version measures usage and shows it; chargeback comes later.
4. Autonomy as in ADR-0003: no merchant allowlist for paying, no human
   approval inside a mandate. Same behaviour on managed and on-prem instances.

## Concepts (glossary)

- **Access Adapter**: reviewed code for one merchant that pins how its access
  is bought, where the credential is in the response, the MCP endpoint and
  balance endpoint it works on, its expiry and the tools Agnes exposes for it.
- **Purchased Access**: a credential Agnes bought through an Access Adapter
  and keeps for later calls, owned by the buying agent and its Funding User,
  with its sharing, expiry and the Wallet Purchases it came from.
- **Access Usage**: one call made through a Purchased Access, with who made
  it, through which surface and how it ended.

The merchant stays a **Merchant** (the glossary lists "vendor" as a word to
avoid).

## Design

### Buying

- New agent tool `wallet_buy_access(adapter, amount_usd, purpose, sharing?,
  renew_access_id?, idempotency_key?, quote_only?)` (native runtime tool, MCP
  foundation tool, `agnes wallet access buy`, `POST /api/v1/wallet/access`).
  Same mandate rules and refusals as `paid_fetch`.
- Release one has exactly one adapter, `apify`. The agent chooses the adapter,
  the amount, the purpose and the initial sharing. It never supplies a URL,
  extraction pointer, MCP endpoint or balance URL. Everything else stays open:
  `paid_fetch` still pays any merchant.
- A Wallet Purchase has a **kind**: `fetch` (today) or `access`. The kind is
  fixed at reservation. For `access`, the response is handed to the adapter
  before anything is persisted: the purchase row keeps only sanitized metadata
  (status, content type, size, SHA-256); the raw body is written once to an
  encrypted vault row as a recovery copy; the outcome never carries a body.
  The idempotency fingerprint of an access purchase covers kind, adapter,
  amount and renewal target. A `paid_fetch` retry that names an access
  purchase's key is refused (`idempotency_conflict`) and never replays it, and
  `paid_fetch` to an adapter's pinned purchase URL is refused
  (`use_buy_access`), so the token cannot be bought into a model context.
  A non-402 answer from an access purchase URL is refused
  (`access_not_offered`) and its body discarded. The finance purchase views
  and CSV show an access purchase's metadata only.
- Payment, provisioning and usability are separate states. The Wallet
  Purchase settles or releases from the chain as today. Provisioning extracts
  the credential into a vault row per **credential generation** and validates
  it against the pinned MCP endpoint; failure leaves the access
  `provisioning_failed` ("possibly paid, provisioning failed"), notifies
  finance, and keeps the recovery copy for a retention period so an admin can
  re-run provisioning (`reprovision`). No person reads the recovery copy in
  release one; it is deleted after successful provisioning or when the
  retention period ends.
- The access becomes usable when its generation is validated and active.
  Expiry is the adapter's returned `expiresAt`, capped by the adapter's
  maximum lifetime (14 days for Apify).

### Records and the MCP projection

- Postgres-only records own the commercial facts: `purchased_access`
  (adapter, owner pair, status, sharing, finance lock and revocation, linked
  MCP source), `purchased_access_groups`, `access_credentials` (generations,
  each with its purchase, vault key, expiry and latest balance observation)
  and `access_usage`.
- `mcp_sources` holds one row per Purchased Access as the execution and
  connection-scope projection (so an agent with `connections_mode='selected'`
  can have it in scope). The link runs from `purchased_access.mcp_source_id`;
  `mcp_sources` (a frozen DuckDB↔PG pair) gets no new column.
- A purchased source is outside every generic MCP path: it has no
  `tool_registry` rows, is never visible through `ResourceType.MCP_SOURCE`
  grants or the "no grant means visible" default, is skipped by the
  grandfather grant seed, and the admin source, secret, tool, grant,
  introspect, test and materialize routes refuse it (`409
  purchased_access_managed`). Credential resolution for it never runs the
  generic chain: `resolve_source_credential` fails closed on a purchased
  source, and only the access executor supplies the exact active credential.

### Sharing and management

- Owner pair: `(buying_agent_id, funding_user_id)`, where the Funding User is
  ADR-0003's human caller of the buying run (for an agent PAT: the agent's
  owner). Managers: that agent acting for that Funding User (its session or
  agent PAT whose funding user is the same person), or the Funding User with a
  human credential. Nobody else, including the agent's owner when the owner is
  not the Funding User, and recipients.
- Sharing is a set: always the owner pair, plus zero or more groups, plus an
  optional `everyone`. No group and no `everyone` means only the owner pair
  (deny by default). A sharing change replaces the whole set in one
  transaction. A group may be added only when the Funding User belongs to it;
  `everyone` is always within reach.
- Reach is enforced at every call, not only when sharing changes: a group
  share authorizes a call only while the Funding User is still a member of
  that group, and a deactivated or deleted Funding User's access is usable by
  nobody.
- Recipients may call the access's tools and see safe metadata (adapter,
  owner, expiry, balance, status). They cannot change sharing, renew, or see
  any credential or configuration.
- Finance (WALLET grant or admin, human credential) may revoke (permanent;
  later agent updates and renewals cannot undo it), narrow sharing and lock it
  (an agent cannot widen a locked access until finance unlocks it), and
  re-run provisioning.

### Calling

- Each adapter declares a bounded tool set with pinned names, descriptions and
  input schemas; the merchant's own descriptions and `readOnlyHint` are never
  exposed or trusted. Release one, `apify`: `apify_search_actors`,
  `apify_fetch_actor_details`, `apify_call_actor` (declared mutating: it
  spends prepaid credit) and `apify_get_dataset_items`, mapped to the Apify
  MCP tools `search-actors`, `fetch-actor-details`, `call-actor` and
  `get-dataset-items`. Each takes an optional `access_id`; without it the
  executor picks a usable access of that adapter (the caller's own first,
  then the one expiring last).
- The adapter tools are code, not rows: they are MCP foundation tools and
  native runtime tools, registered at startup on every replica and transport,
  so a purchase needs no registration and no restart. Every surface reaches
  one REST route, `POST /api/v1/wallet/access/tools/{tool}/call`, behind which
  one executor authorizes, checks expiry and revocation, resolves the exact
  credential, forwards and records usage. Admin test calls use the same
  executor. Materialization of purchased sources is not offered.
- An agent with `connections_mode='selected'` may use a Purchased Access only
  when its MCP source is in the agent's connection scope, except the buying
  agent itself.
- Destination: the executor connects only to the adapter's pinned MCP
  endpoint, HTTPS only, to a public address resolved at connect time with the
  connection pinned to the checked address (DNS-rebinding safe), no redirects,
  and every request (including an SSE-announced message endpoint) must stay on
  the pinned origin. This is independent of the instance's MCP URL policy
  switches and of `ssrf_allowed_hosts`.
- Results: the active and earlier credentials of the access are scrubbed from
  results, errors and logs (raw, URL-encoded and base64 forms); errors reach
  the caller as typed codes; logs carry metadata only. A merchant that encodes
  its credential some other way can still leak it; the user docs say so.
  Results are capped in size and the tool descriptions say the output is
  untrusted merchant data.

### Usage ledger

- `access_usage` gets a row before dispatch (`started`) and is finalized
  after: `ok`, `denied`, `upstream_error`, `timeout`, `cancelled`; a row
  still `started` after the call timeout plus a margin becomes `unknown`. A
  denied call is recorded too. Telemetry never causes a retry.
- A row carries ids (call, access, credential generation, purchase, MCP
  source, tool), the authenticated human, agent, session and turn when known,
  transport, timestamps and latency, and the authorization basis (`owner`,
  the group ids that allowed it, or `everyone`). It never carries arguments,
  bodies, credentials or upstream error text. Overlapping groups are recorded
  as a list; a call is not attributed to one department.
- Balance observations (timestamp + value, or `unknown` when polling failed)
  are separate evidence from call counts; call counts are not costs.

### Expiry, renewal, balance

- Expiry and revocation are checked at every dispatch; the reconciler also
  marks expired accesses, disables their MCP source and sends notices
  (expiring within 48 hours, low balance, provisioning failed).
- Renewal is a new mandated purchase by a manager (`renew_access_id`), never
  a top-up assumption. One renewal at a time per access (`renewal_in_flight`).
  It creates a new credential generation that becomes active only after
  validation, atomically superseding the previous one; sharing is kept. A
  revoked access cannot be renewed. Superseded generations stay in the vault
  until their own expiry; in release one tools use only the active generation,
  so runs and datasets created under an older token are not reachable through
  Agnes (documented).
- Balance is polled from the adapter's pinned balance endpoint; a failure
  records `unknown`, never zero.

### Switches and settings

- Buying access is new spending: gated by the `wallet` switch, and the
  wallet's network must match the adapter's (Apify: `base`), else
  `access_network_unavailable`. Calling a Purchased Access already bought is
  not new spending: it keeps working with the switch off until expiry or
  revocation. A wallet freeze stops buying, not calling; finance stops
  calling with revoke.
- `wallet:` settings: `access_call_timeout_seconds` (60),
  `access_max_result_bytes` (1048576), `access_expiry_notice_hours` (48),
  `access_low_balance_usd` ("0.5"), `access_balance_poll_minutes` (60),
  `access_recovery_retention_days` (15), `access_usage_unknown_after_seconds`
  (300).

## Release one

One Apify adapter with pinned endpoints and a bounded tool set; buy, share
(self, groups, everyone), revoke, narrow and lock; usage reporting; expiry
enforcement; basic balance visibility; manual renewal as a new purchase.

## Out of scope

Merchants without an adapter, agent-supplied extraction pointers, endpoints or
balance URLs, generic adapter onboarding, in-place top-up and automatic
renewal, materialization of purchased sources, REST-only merchants without an
MCP endpoint (later: a `broker_git`-style proxy), usage-based chargeback,
quotas beyond the existing per-minute rate limit, access to runs or storage
created under a superseded generation, per-agent private credentials
(`agent_credentials` stays as is).
