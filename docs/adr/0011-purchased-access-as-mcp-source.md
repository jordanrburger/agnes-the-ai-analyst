---
status: proposed
---

# Purchased access is its own record, executed as a deny-by-default MCP source; the buying agent decides who shares it

When an agent buys access (a prepaid token or API key) from a merchant, Agnes
buys it only through a reviewed **Access Adapter** that pins the purchase URL,
where the credential is in the response, the MCP endpoint and balance
endpoint it works on and the tools exposed for it. A pending credential
operation holding the access's single provisioning slot is recorded before
any money moves; its token and lease are checked inside the same
transactions that reserve and sign the payment, so renewals are serialized
even when a holder stalls, and one recovery table resumes every crash point
without paying again (a settled purchase whose response was lost is
re-requested only from a merchant verified to replay the same credential,
otherwise it ends visibly as `delivery_unrecoverable`). The response is contained before anything is
persisted: the credential goes to the vault, the Wallet Purchase row keeps a
typed metadata projection only, and nothing returns it to the agent. The commercial record (`purchased_access`, credential generations,
owner pair, sharing, lifecycle, usage) lives in its own Postgres tables; an
`mcp_sources` row is only the execution and connection-scope projection,
outside every generic MCP path (no grants, no tool rows, admin routes refuse
it). The adapter's tools are code registered on every transport at startup,
and every call goes through one executor that resolves the caller's
identity (acting agent and Funding User), authorizes, revalidates right
before `tools/call`, resolves the exact credential, connects only to the
pinned public HTTPS endpoint with receive-time limits and context-scoped log
scrubbing, and records usage before and after dispatch.

The buying agent, acting for its Funding User, may share the access without
any approval, but never beyond that person's reach (themselves, a group they
belong to, or everyone), and reach is re-checked at every call. Finance can
revoke, narrow and lock. The first release measures usage; it does not charge
back.

## Considered Options

- **Return the token to the agent and let it call the merchant.** Rejected:
  the credential would sit in a model context, transcripts and logs, could
  not be shared or revoked, and usage could not be attributed.
- **A dedicated back-office agent or a finance approval step before sharing.**
  Rejected by the product owner: any agent may scout and share under its
  mandate; the cap is its human's reach.
- **Let the agent supply the extraction pointer and MCP endpoint for any
  merchant.** Rejected for release one: payment is not authorization to
  register a destination; a cheap merchant would buy the right to register an
  internal or impersonating endpoint, and raw responses would leak the token.
  Paying any merchant per call (`paid_fetch`) stays open.
- **Make the `mcp_sources` row the whole record and reuse its grants.**
  Rejected: its "no grant means visible to everyone" default, admin seeding of
  Everyone and separate tool grants cannot express deny-by-default ownership
  by an agent and a person, and removing the last grant would reopen it.
- **Register each purchase's tools as `tool_registry` passthrough rows.**
  Rejected: registration is startup-time per replica, so a new purchase would
  need a restart, and the merchant's own descriptions and read-only hints
  would be exposed and trusted.
- **A generic REST merchant proxy.** Deferred: MCP covers the first merchant;
  a `broker_git`-style proxy can be added for REST-only merchants without
  changing the access model.
- **Store in `agent_credentials`.** Rejected for shared access: those bind to
  one agent and cannot be shared with groups.

## Consequences

- A new merchant needs a reviewed adapter (code), not configuration.
- An access purchase's response body is never stored in the purchase row or
  replayed; a failed provisioning is "possibly paid, provisioning failed" and
  is re-run from an encrypted recovery copy, which no person reads in release
  one.
- Expiry and revocation hold at every dispatch, re-checked immediately
  before `tools/call`; renewal is a new mandated purchase producing a new
  credential generation, activated by a fenced transition only after
  validation, never undoing a revocation.
- Generic MCP code consults Postgres to classify a source before resolving a
  credential and refuses when it cannot; DuckDB instances, which cannot hold
  purchased access, are unaffected. The source id is fixed when the access
  opens, and the projection's `enabled` is derived under the access lock
  shared with revoke and expiry.
- The first successful recovery copy and the stored credential are written
  atomically under the access lock and the operation fence and never
  overwritten.
- A merchant that encodes its credential into tool output in some unforeseen
  form can still leak it; Agnes scrubs known forms and says so.
- Calls through an access already bought keep working when the `wallet`
  switch is off; only buying is new spending.
