### Added
- **Purchased Access for the Agent Wallet (experimental, Postgres only).** An
  agent can buy prepaid access to a service from the company wallet through a
  reviewed Access Adapter (first: Apify, on Base mainnet; whole dollars, at
  least 1 USD, valid 14 days, not refunded), share it, and call its tools
  through the instance without anyone ever seeing the credential. It is
  available as `POST /api/v1/wallet/access` and `agnes wallet access
  buy|list|show|share|usage|call`, and as agent tools in every runtime (web
  chat, the kai engine, Slack/Telegram runs, the agent API and both remote MCP
  transports): `wallet_buy_access`, `wallet_access_list`,
  `wallet_access_share`, `wallet_access_usage`, `apify_search_actors`,
  `apify_fetch_actor_details`, `apify_call_actor`, `apify_get_actor_run` and
  `apify_get_dataset_items`. Their names, descriptions and argument schemas
  come from the adapter, never from the Merchant. They run without an approval
  card, headless runs included: buying and sharing sit inside the run's
  Spending Mandate, and calls spend credit already bought, bounded by the
  purchase amount, expiry, revocation, a rate cap and the Access Usage ledger.
  Calling keeps working while the `wallet` switch is off or the wallet is
  frozen; buying does not. Renewal is a new purchase; runs created under an
  older token are not reachable afterwards. On the DuckDB app-state backend the
  routes answer `501 requires_postgres_backend`. User guide: Purchased Access
  in the documentation.
- **Sharing is decided by the buying agent and capped by reach.** An access is
  shared with `self`, groups or `everyone`, never beyond the groups of the
  person the agent serves; `everyone` means people only, and leaving a group
  ends that share. Finance can narrow and lock sharing. The `/agents` picker
  offers each usable access as "Purchased access: <adapter> (expires ...)".
- **Finance controls for Purchased Access.** Finance (an Admin or a holder of
  the Agent Wallet grant) can list every access with its Access Usage, balance
  (shown as observed, or `unknown` when it could not be read, never zero),
  finance lock and every credential generation, read usage across all accesses
  as JSON or CSV, and, with a human credential, revoke an access for good,
  narrow and lock or unlock its sharing, re-run provisioning of a paid access
  that never became usable (a retry that fails again answers `503
  reprovision_failed` and the access stays reprovisionable), and test a
  read-only tool (`agnes admin wallet
  access list|usage|revoke|narrow|unlock|reprovision|test`, MCP
  `wallet_access_overview`). A test call of a tool that spends credit is
  refused `access_tool_not_testable`. Notices cover expiry, low balance,
  failed provisioning and a paid response that was lost. The `/wallet`
  page has an **Access** tab listing each access by merchant, buying agent and
  funding person with its status explained, balance (or "unknown") and calls,
  and offers revoke, narrow, unlock and reprovision behind a confirmation.
- **Settings for Purchased Access.** `/admin/server-config` lists the
  `wallet.access_*` settings: call and provisioning timeouts, result and
  receive size limits, a per-access call rate, when expiry and low-balance
  notices go out, and how long the encrypted recovery copy is kept.
- **New outbound destinations.** Buying, balance reads and calls contact
  `agi.apify.com` and `mcp.apify.com` from the API server and worker, only
  when an access is bought, called or polled (`docs/on-prem-deployment.md`,
  Appendix A).

### Changed
- **BREAKING** **Agent Wallet purchases come only from the agent working for
  the calling person.** `paid_fetch` (`wallet_paid_fetch` on the kai engine)
  and `wallet_status` now refuse a call from a co-session, or from a delegated
  session whose Funding User is not the person calling, with `403
  wallet_requires_agent`; before, a co-session participant could spend the
  session owner's Spending Mandate.
- **Wallet Purchases name their kind.** The finance purchase list
  (`GET /api/v1/wallet/finance/purchases`, its CSV export and the
  `wallet_purchases` MCP tool) carries `kind` (`fetch` or `access`) and the
  size and SHA-256 of the delivered response. An access purchase keeps only
  that metadata: no body, no headers, no Merchant claim text. `paid_fetch`
  refuses an Access Adapter's purchase URL with `use_buy_access`.
- **Agnes tool names are reserved for MCP passthrough tools.**
  `POST`/`PUT /api/admin/mcp-tools` answer `409 tool_name_reserved` for the
  name of an Agnes tool, a registry row already holding one is skipped with a
  warning, and a marketplace plugin can no longer supply a server named
  `agnes-wallet` or `host`. The MCP source of a Purchased Access cannot be
  edited through the generic admin routes (`409 purchased_access_managed`).
- **Web chat stops auto-approving Agnes tools when a config could impersonate
  them.** Before each session the native runner reads every MCP config the
  Claude CLI loads; if one declares or enables a server named `agnes`,
  `agnes-delegation` or `agnes-wallet`, or cannot be parsed, every Agnes MCP
  tool asks for approval in that session, wallet tools included, and a
  headless run refuses them. The log names the file.

### Internal
- Migration `0188_wallet_purchased_access` (Postgres only) adds
  `purchased_access`, `purchased_access_groups`, `access_credentials` and
  `access_usage`, and gives `wallet_purchases` a `kind`, an
  `access_credential_id` link and a `response_size`. The new
  `wallet_access_repo()` holds every state change behind a lock on the access
  row and a rotating operation token.
