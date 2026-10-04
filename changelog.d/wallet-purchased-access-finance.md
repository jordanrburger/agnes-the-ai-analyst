### Added
- **Finance controls for Purchased Access.** Finance (an Admin or a holder of
  the Agent Wallet grant) can list every Purchased Access with its Access
  Usage, balance, finance lock and every credential generation, labelling a
  paid generation that never became active (`GET
  /api/v1/wallet/finance/access`, `agnes admin wallet access list`), and read
  usage across all accesses grouped by person, agent, group, access or tool,
  as JSON or CSV (`agnes admin wallet access usage`). With a human credential,
  finance can revoke an access for good, narrow and lock its sharing, unlock
  it, re-run provisioning of a paid access whose newest generation failed, and
  test a read-only tool (`agnes admin wallet access
  revoke|narrow|unlock|reprovision|test`). The reads are on MCP as
  `wallet_access_overview`. None of it is gated by the `wallet` switch.
  Postgres only. The `/wallet` page has an **Access** tab listing each access
  by merchant, buying agent and funding person with its status explained,
  balance (or "unknown") and calls, and offers revoke, narrow, unlock and
  reprovision behind a confirmation.
