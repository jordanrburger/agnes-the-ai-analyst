# Shared purchased access — design

Status: accepted; implemented as release one, mainnet acceptance pending. Builds on the Agent Wallet (ADR-0002–0005), decisions taken
with the product owner on 2026-10-02, the design review of 2026-10-03 and
the two plan reviews of 2026-10-04.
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
  fixed at reservation. Before any money moves, Agnes records a pending
  credential operation (a new Purchased Access, or the next generation of an
  existing one) that holds the access's single provisioning slot; the Wallet
  Purchase is reserved with a link to it. For `access`, every response is
  handed to the adapter before anything is persisted: the purchase row keeps
  a typed projection only (status, media type from a closed list, body
  length, SHA-256, and a strictly validated settlement transaction hash and
  network) and never header or merchant-claim text; the raw body is kept only
  as an encrypted vault recovery copy (the first successful one is never
  overwritten); the outcome never carries a body or headers. The idempotency
  fingerprint of an access purchase covers kind, adapter, amount, renewal
  target and initial sharing, and a replay is matched on kind before
  fingerprint. A `paid_fetch` retry that names an access
  purchase's key is refused (`idempotency_conflict`) and never replays it, and
  `paid_fetch` to an adapter's pinned purchase path (or below it) is refused
  (`use_buy_access`), so the token cannot be bought into a model context.
  A non-402 answer from an access purchase URL is refused
  (`access_not_offered`) and its body discarded; a quote creates nothing. The
  finance purchase views and CSV show an access purchase's metadata only. A
  second identical access purchase on one mandate within ten minutes is
  refused as a duplicate intent, like any purchase.
- Fencing: the pending operation carries a token and a lease. Reserving and
  signing an access purchase check, in the same transaction as the money
  transition, that the operation is still pending with that token and an
  unexpired lease; a holder whose lease expired cannot pay. A live lease is
  never claimed by a retry, a poll or the reconciler.
- Crash safety: the process may die after any persisted step (operation
  opened, reserved, signed, response captured, response recorded, credential
  stored, activated). One recovery table decides what happens next from the
  linked purchase's state and the kept recovery copy: no purchase and an
  expired lease, or a refused or released purchase, ends the operation and
  frees the slot with no money moved; a signed purchase with no delivered
  response is re-sent with its stored authorization while it is valid; a
  captured successful response is provisioned; a settled purchase whose
  response was never captured is re-requested only when the adapter has
  verified that the merchant replays the same credential for a used
  authorization, and otherwise ends visibly as `delivery_unrecoverable` with
  a finance notice and no further payment. A retry with the same key never
  pays again.
- The first successful recovery copy is kept: the comparison and the write
  happen in one transaction under the access lock and the operation fence.
  The stored credential is written once and never overwritten.
- Payment, provisioning and usability are separate states. The Wallet
  Purchase settles or releases from the chain as today. Provisioning extracts
  the credential into a vault row per **credential generation** and validates
  it against the pinned MCP endpoint; failure leaves the access
  `provisioning_failed` ("possibly paid, provisioning failed"), notifies
  finance, and keeps the recovery copy for a retention period so an admin can
  re-run provisioning (`reprovision`). No person reads the recovery copy in
  release one; it is deleted after successful provisioning or when the
  retention period ends.
- The access becomes usable when its generation is validated and activated
  by a fenced transition: only the current pending generation, holding the
  current operation token, newer than the active one, on an access that is
  not revoked. Activation is separate from the retryable MCP projection and
  cleanup, whose failures never mark a credential failed. Expiry is the
  adapter's returned `expiresAt`, capped at the linked purchase's immutable
  reservation time (read from the purchase on every run, including recovery)
  plus the adapter's maximum lifetime (14 days for Apify); an already-expired
  token is rejected. Every credential gets a cleanup deadline when its
  operation opens, whatever state it ends in.

### Records and the MCP projection

- Postgres-only records own the commercial facts: `purchased_access`
  (adapter, owner pair, status, sharing, finance lock and revocation, linked
  MCP source), `purchased_access_groups`, `access_credentials` (generations,
  each with its purchase, vault key, expiry and latest balance observation)
  and `access_usage`.
- `mcp_sources` holds one row per Purchased Access as the execution and
  connection-scope projection (so an agent with `connections_mode='selected'`
  can have it in scope). The link runs from `purchased_access.mcp_source_id`,
  a deterministic id assigned when the access opens, before the projection
  row exists, so the source is classified as purchased from the start;
  `mcp_sources` (a frozen DuckDB↔PG pair) gets no new column. One writer
  maintains the projection under the access row lock, the same lock revoke
  and expiry take, and derives `enabled` from the access's current state, so
  a delayed write can never re-enable a revoked or expired access.
- A purchased source is outside every generic MCP path: it has no
  `tool_registry` rows, is never visible through `ResourceType.MCP_SOURCE`
  grants or the "no grant means visible" default, is skipped by the
  grandfather grant seed, and the admin source, secret, tool, grant,
  introspect, test and materialize routes refuse it (`409
  purchased_access_managed`). Credential resolution for it never runs the
  generic chain: `resolve_source_credential` fails closed on a purchased
  source, and only the access executor supplies the exact active credential.

### Sharing and management

- Every surface resolves its caller once into an access caller: acting
  agent, actual Funding User (ADR-0003; for an agent PAT the agent's owner;
  for a person without an agent, that person), whether the credential is a
  human one, session and turn. An identity whose Funding User cannot be
  resolved is refused before anything else.
- Owner pair: `(buying_agent_id, funding_user_id)`. The exact pair is used
  for calls, discovery, automatic selection, management and the
  connection-scope exception; a shared agent acting for another person is not
  the owner. Managers: that agent acting for that Funding User (its session or
  agent PAT whose funding user is the same person), or the Funding User with a
  human credential. Nobody else, including the agent's owner when the owner is
  not the Funding User, and recipients.
- Sharing is a set: always the owner pair, plus zero or more groups, plus an
  optional `everyone`. No group and no `everyone` means only the owner pair
  (deny by default). Every sharing change, by a manager or by finance, is one
  transaction under the access row lock that reads the current set, decides
  widening or narrowing, writes the new set and applies any finance lock.
  Narrowing means `everyone` turned off or kept off, and groups that are a
  subset of the current ones, or any groups when the current set is
  `everyone` and the change turns `everyone` off. Adding a group while
  keeping `everyone` is widening. A manager may always narrow, even while locked. A group may be added only when the Funding User belongs to it;
  `everyone` is always within reach.
- Reach is enforced at every call, not only when sharing changes: a group
  share authorizes a call only when the calling person (the caller's Funding
  User) and the access's Funding User are both still members of that group, and a deactivated or deleted Funding User's access is usable by
  nobody.
- Recipients may call the access's tools and see safe metadata (adapter,
  owner, expiry, balance, status). They cannot change sharing, renew, or see
  any credential or configuration.
- Finance (WALLET grant or admin, human credential, routes under
  `/api/v1/wallet/finance/access…`) may revoke (permanent;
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
  then the one expiring last). Arguments are validated against the pinned
  schema. The pinned MCP endpoint names its tool selection explicitly
  (`https://mcp.apify.com/?tools=search-actors,fetch-actor-details,call-actor,get-dataset-items`,
  confirmed before the build against captured fixtures), since the hosted
  server's defaults may change.
- Approvals are decided per exact tool name, the same on the native runtime
  and the kai engine: reads run without a card; `wallet_buy_access` and
  `wallet_access_share` run without a card (the mandate and ownership are the
  authorization; sharing is the agent's own decision); `apify_call_actor`
  and every other adapter tool also run without a card, headless included:
  spending prepaid credit of access already bought is inside the mandate's
  autonomy, bounded by the purchase amount, expiry, revocation, the rate cap
  and the usage ledger.
- The adapter tools are code, not rows: they are MCP foundation tools and
  native runtime tools, registered at startup on every replica and transport,
  so a purchase needs no registration and no restart. Every surface reaches
  one REST route, `POST /api/v1/wallet/access/tools/{tool}/call`, behind which
  one executor authorizes, checks expiry and revocation, resolves the exact
  credential, forwards and records usage. Admin test calls use the same
  executor. Materialization of purchased sources is not offered.
- An agent with `connections_mode='selected'` may use a Purchased Access only
  when its MCP source is in the agent's connection scope, unless the caller
  is a manager of the access (the owner pair's agent acting for the owner
  pair's Funding User). The agents page offers usable Purchased Access as
  connections, and the scope write check accepts them for a writer who can
  use them.
- Immediately before `tools/call` is sent (after the MCP session has
  initialized), the executor re-checks the access state, expiry, reach,
  connection scope and the active generation; a failure sends nothing. A
  call already sent completes and is recorded. Calls are rate-limited per
  access and calling person (`access_rate_limit_per_minute`, per process).
- Destination: the executor connects only to the adapter's pinned MCP
  endpoint, HTTPS only, to a public address resolved at connect time with the
  connection pinned to the checked address (DNS-rebinding safe), no redirects,
  `Accept-Encoding: identity` with any other encoding refused, at most
  `access_max_receive_bytes` received per response stream before the MCP SDK
  parses it, and every request (including an SSE-announced message endpoint)
  must stay on the pinned origin. This is independent of the instance's MCP URL policy
  switches and of `ssrf_allowed_hosts`.
- Results: the tokens of the access's current and recent generations,
  snapshotted before dispatch, are scrubbed from results and errors (raw,
  URL-encoded, JSON-escaped and base64 forms, dictionary keys included);
  errors reach the caller as typed codes. Every code path that may see a
  token, starting before the first network request of an access purchase
  when no token is known yet, runs inside a credential scope whose logging
  filter drops all transport diagnostics (httpx, httpcore, h11, h2, hpack)
  and MCP SDK debug records, scrubs every other record, removes structured
  extra fields and stack text, and leaves logging elsewhere untouched.
- A purchased source is classified from Postgres before any generic MCP
  dispatch resolves a credential; when classification is unavailable the
  dispatch is refused. Only the typed DuckDB-backend condition counts as "no
  purchased sources", so ordinary MCP on DuckDB instances is unchanged. A merchant that encodes
  its credential some other way can still leak it; the user docs say so.
  Results are capped in size and the tool descriptions say the output is
  untrusted merchant data.

### Usage ledger

- `access_usage` gets a row before dispatch (`started`) and is finalized
  after: `ok`, `denied`, `upstream_error`, `timeout`, `cancelled`; a row
  still `started` after the call timeout plus a margin becomes `unknown`. A
  denied call is recorded too. Telemetry never causes a retry.
- A row carries ids (call, access, credential generation, purchase, MCP
  source, tool), the authenticated human, agent, Funding User, session and
  turn when known, the server-derived credential kind, the transport as
  reported by the client (labelled self-reported), timestamps and latency, and the authorization basis (`owner`,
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
  `access_provision_timeout_seconds` (30), `access_max_result_bytes`
  (1048576), `access_max_receive_bytes` (4194304),
  `access_rate_limit_per_minute` (30), `access_expiry_notice_hours` (48),
  `access_low_balance_usd` ("0.5"), `access_balance_poll_minutes` (60),
  `access_recovery_retention_days` (15), `access_usage_unknown_after_seconds`
  (300), `access_operation_lease_seconds` (120).
- The user guide for calling a Purchased Access is its own page without the
  `wallet` switch requirement, since calling works with the switch off.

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
