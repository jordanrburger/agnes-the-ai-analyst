---
status: proposed
---

# Purchased access becomes a shared MCP source; the buying agent decides who shares it

When an agent buys access (a prepaid token or API key) from a vendor, Agnes
extracts the credential from the purchase response on the server, stores it in
the vault and never returns it to the agent. The access is published as an
ordinary passthrough MCP source (`mcp_sources` + `mcp_secrets`), so every agent
runtime and every client already able to use MCP sources can use it, with the
existing per-group visibility, tool grants, redaction and server-side
credential injection. The buying agent may share it, but never beyond the
reach of the human it serves (that person, a group they belong to, or
everyone); finance and admins can always narrow or revoke. Calls through such a
source are recorded in a usage ledger; the first release measures and does not
charge back.

Buying access is limited to vendors with a reviewed adapter (Apify first) that
pins the purchase URL, credential location, MCP endpoint, balance endpoint and
tool list, because payment alone must not authorize an agent to register an
arbitrary MCP destination. The commercial record (`purchased_access`,
credential generations, ownership, sharing, lifecycle) lives in its own tables;
`mcp_sources` is only the execution projection, deny-by-default.

## Considered Options

- **Return the token to the agent and let it call the vendor.** Rejected: the
  credential would sit in a model context, transcripts and logs, could not be
  shared or revoked, and usage could not be attributed.
- **A dedicated back-office agent or a finance approval step before sharing.**
  Rejected by the product owner: any agent may scout and share under its
  mandate; the cap is its human's reach.
- **A generic REST vendor proxy.** Deferred: MCP covers the first vendors
  (Apify has an MCP server); a `broker_git`-style proxy can be added for
  REST-only vendors without changing the access model.
- **Let the agent supply the extraction pointer and MCP endpoint for any merchant.**
  Rejected for release one: a cheap merchant would buy the right to register an
  internal or impersonating endpoint, and raw responses would leak the token.
- **Store in `agent_credentials`.** Rejected for shared access: those bind to
  one agent and cannot be granted to groups.

## Consequences

- Wallet purchases can now create MCP sources without an admin, so the
  internal creation path must pin the endpoint to the vendor the agent paid,
  run the same URL policy as admin-registered sources, and mark the source as
  purchase-owned.
- A credential the vendor revokes or that expires disables the source; renewal
  rotates the secret in place.
- Usage attribution relies on the forward seam both MCP transports and the REST
  passthrough already share.
