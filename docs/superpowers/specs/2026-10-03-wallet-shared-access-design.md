# Shared purchased access — design

Status: proposed. Builds on the Agent Wallet (ADR-0002–0005) and decisions taken
with the product owner on 2026-10-02.

## Problem

An agent can pay per call, but many vendors sell **access**: a prepaid token,
an API key or credits (Apify sells a prepaid bearer token for 1–N USD, valid
14 days, usable on `api.apify.com` and its MCP server `mcp.apify.com`). Today a
purchase returns the vendor's response to the agent, so the token would land in
the agent's context, and nothing lets other agents or people reuse what was
bought or shows who used it.

## Decisions (product owner, binding)

1. Any agent that bought access under its Spending Mandate may decide itself,
   following its instructions, to offer it to others. No special back-office
   agent and no finance approval step.
2. Sharing is capped by the reach of the human the agent serves: only that
   person, a group that person belongs to, or everyone (the Everyone group).
3. First version measures usage and shows it; cost allocation (chargeback)
   comes later.

## Concepts (glossary)

- **Vendor**: a business an agent bought from (today's Merchant, by origin).
- **Purchased Access**: a credential Agnes bought and stores for later calls,
  with its vendor, endpoint, expiry, sharing and the Wallet Purchase it came from.
- **Access Usage**: one call made through a Purchased Access, attributed to
  user, agent, session and turn.

## How it works

1. **Buy access.** New agent tool `wallet_buy_access` (runner + MCP foundation
   tool, same mandate rules as `paid_fetch`; quote first) and route
   `POST /api/v1/wallet/access`. The agent names the purchase URL, max price,
   purpose, where the credential is in the response (JSON pointer, e.g.
   `/token`), the vendor's MCP endpoint that accepts it as a bearer token (e.g.
   `https://mcp.apify.com`), an optional balance URL, the expiry if the vendor
   documents one, and the initial sharing (`self`, `group:<id>`, `everyone`).
   Agnes pays through `WalletService`, extracts the credential server-side,
   stores it in the vault and **never returns it**: the agent gets an
   access id, the vendor endpoint, the expiry and the tool names it can now use.
   If extraction fails the purchase still stands (money is spent) and the
   response body is kept server-side for an operator, not returned raw.
2. **Expose as an MCP source.** The access becomes a `scope='shared'`,
   `auth_method='bearer'` row in `mcp_sources` (the existing passthrough
   machinery) with the token in `mcp_secrets`, created through a new internal
   path (not the admin route) and linked to the access. Tools are discovered
   from the vendor endpoint (existing introspection) and registered as
   passthrough tools; visibility uses the existing `ResourceType.MCP_SOURCE`
   grants and `tool_grants`, set from the sharing choice. Agents still need the
   source in their "Connections in scope" when their connection mode is
   `selected`; with `all` they see it if their human can.
3. **Share later.** `PUT /api/v1/wallet/access/{id}/sharing` by the buying
   agent (its session or agent PAT) or its human; refused beyond the human's
   reach. Finance/admin can always narrow or revoke.
4. **Measure.** A new `mcp_tool_calls` ledger written at the single forward
   seam (`invoke_passthrough_tool` and `_forward_with_gates`) for calls through
   sources linked to a Purchased Access: user, agent, session, turn, source,
   tool, status, latency. The finance overview and `agnes admin wallet access`
   show usage per access by user, group and agent.
5. **Expiry and renewal.** Expired access is disabled (source `enabled=false`)
   by the reconciler; a notice goes out 2 days before expiry and when a balance
   URL reports a low balance. An agent with a mandate can renew with
   `wallet_buy_access(renew_access_id=…)`, which rotates the vault secret in
   place so sharing and tool grants stay.

## Changes after review (GPT Astra, 2026-10-03)

- **Vendor adapters, Apify first.** Buying *access* (not per-call payment)
  works only for vendors with a reviewed adapter that pins the purchase URL,
  where the credential is in the response, the MCP endpoint that accepts it,
  the balance endpoint, the expiry field and a reviewed tool list with fixed
  descriptions. The agent still decides what to buy and with whom to share;
  per-call `paid_fetch` stays open to any merchant. No agent-supplied JSON
  pointers or endpoints in release one.
- **Separate purchase kind before persistence.** An access purchase never
  stores or replays the raw response body; only sanitized metadata is kept, and
  an encrypted recovery copy with audited admin-only access exists for
  "paid, provisioning failed". Idempotency is bound to the purchase kind, the
  adapter and the renewal target.
- **Own records, MCP as projection.** PG-only `purchased_access` and
  `access_credentials` (generations) hold ownership (buying agent + funding
  user), purchases, pinned endpoints, lifecycle and sharing; `mcp_sources` +
  vault are the execution projection. Purchased sources resolve exactly their
  active credential and fail closed (no fallback to env or other secrets).
- **Deny by default.** A purchased source with no grant is visible to nobody
  but its owner pair; `self` is implemented explicitly; source and tool grants
  change atomically; finance revocation is sticky against later agent updates.
  Only the buying agent with its funding user (or that user) manages sharing;
  recipients can only call tools.
- **Network.** Connections to purchased endpoints are HTTPS to public addresses
  only, checked at connect time with DNS-rebinding protection and on redirects.
- **One executor, a real ledger.** REST passthrough and both MCP transports go
  through one executor that authorizes, resolves the credential, forwards and
  records an `access_usage` row persisted before dispatch and finalized after
  (outcomes: ok, denied, upstream error, timeout, cancelled, unknown), without
  arguments, bodies, credentials or raw errors. Expiry and revocation are
  enforced at every dispatch.
- **Tools without restart.** Purchased tools must become callable on every
  replica and transport without a restart.
- **Renewal** is a new mandated purchase producing a new credential generation,
  activated atomically after validation; never assumed to top up or to undo a
  revocation. Balance polling failure means "unknown", not zero.

## Out of scope

Arbitrary vendors without an adapter, agent-supplied extraction pointers or balance URLs, automatic renewal, materialization, REST-only vendors without an MCP endpoint (later: a `broker_git`-style vendor
proxy); usage-based chargeback; quotas beyond the existing per-minute rate
limit; per-agent private credentials (`agent_credentials` stays as is).
