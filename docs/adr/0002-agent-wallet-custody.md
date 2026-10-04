---
status: proposed
---

# Agent Wallet custody: one vault-held operating key per instance, bounded by balance

Agnes signs x402 payments with one operating wallet per instance whose
private key lives in the vault (`wallet/operating_key`, Fernet-encrypted,
set through a write-only admin endpoint). Signing goes through one narrow
`PaymentSigner` that accepts only a validated EIP-3009 transfer
authorization for the pinned USDC contract, never arbitrary bytes or typed
data. The company's treasury stays outside Agnes; finance refills the
operating wallet by hand, so its balance, not Agnes's database limits, is
the bound on loss if the application itself is compromised. This works the
same on managed and on-prem instances and adds no cloud-provider dependency.

## Considered Options

- **Managed MPC wallet (Coinbase CDP, Turnkey, Privy).** Keeps the key out
  of Agnes, but makes a third-party service mandatory for a feature that
  must run on-prem, and does not stop misuse of a legitimately authorized
  signing credential. A second `PaymentSigner` implementation later, chosen
  by configuration.
- **Smart-account spend permissions / session keys.** On-chain limits that
  survive an application compromise, but x402's smart-account route
  (ERC-7710) is separate from the EIP-3009 route merchants accept today, and
  merchant support is unproven. Revisit when merchants support it.
- **Wallet per user or per agent.** Smaller blast radius per wallet, but
  every wallet needs funding and gas-free top-ups by finance; one wallet
  plus per-purchase attribution answers "who spent what" without that.

## Consequences

- Allowances and mandates bound misuse through an intact Agnes; they do not
  bound theft of the key. The docs and the finance page say so.
- A suspected key leak is handled by moving funds and retiring the address
  (a new `wallets` row), not by rotating vault encryption.
- Retiring a key stops new signing only. Authorizations already signed by the
  old address stay outstanding, and reconciliation keeps scanning a retired
  wallet until none is left. Turning the feature off works the same way: no
  new spending, but reconciliation and finance visibility continue.
- Spending Mandates are bound to the wallet they were granted on. Retiring a
  wallet (deleting or replacing the key) expires its active mandates in the
  same transaction, and users grant again on the new wallet; a mandate is
  never carried over to a key it was not granted for.
- Replacing the key does not lift a freeze. A wallet retired while frozen
  hands the freeze to the next wallet, so deleting and setting the key is not
  a way around finance's freeze. A new wallet that reuses a retired address
  resumes that address's scan cursor, so old transfers are not re-read as
  unexplained outflows.
- Reconciliation flags any on-chain outflow with no matching purchase.
