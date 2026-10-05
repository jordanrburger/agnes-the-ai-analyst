---
status: proposed
---

# Agents buy through an explicit, server-side purchase tool

An agent buys by calling one tool, `paid_fetch`, which reaches the Agnes
server through the sandbox relay like `delegate_to_agent` does. The server
makes the request, reads the 402 terms, validates them against pinned
network and asset, runs the checks, reserves, signs, retries with the
payment header and returns the body. The agent never holds the key, a
signed authorization or a merchant credential. Outbound requests use the
SSRF-safe client (`src/net/ssrf_safe_client.py`), HTTPS only, and never
follow a redirect to another origin.

## Considered Options

- **Pay any 402 transparently in the egress proxy.** Rejected: spending
  becomes a side effect of an ordinary fetch, with no purpose, expected
  deliverable or mandate in the request, and the proxy would need wallet
  state and signing.
- **Give the agent a signing tool and let it speak x402 itself.** Rejected:
  the agent would hold an authorization it can replay or leak, and every
  check would depend on the agent calling it.

## Consequences

- Purchase requests run from the Agnes server, so the server needs internet
  egress to whatever merchant an agent picks; `docs/on-prem-deployment.md`
  Appendix A lists it.
- The tool is registered in every run and ungated in the chat approval flow
  (the mandate is the approval). The server checks the live switch and the
  mandate on every call and refuses cleanly; nothing about the wallet is
  decided inside the sandbox.
- One settlement is not one execution. Re-sending the same authorization
  cannot pay twice, but the merchant may perform a non-idempotent request
  twice; the agent gets the purchase id to retry by, and merchants that
  return the cached response for a repeated authorization are preferred.
- Agents on the kai engine reach the same `POST /api/v1/wallet/purchases`
  endpoint through the MCP foundation tool `wallet_paid_fetch` (plus
  `wallet_status` and `wallet_discover`), also without an approval card. The
  server-side checks are identical to the native runtime's.
