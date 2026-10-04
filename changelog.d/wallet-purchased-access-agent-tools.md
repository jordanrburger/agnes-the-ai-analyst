### Added
- **Purchased Access tools for agents.** Every agent runtime (web chat, the
  kai engine, Slack/Telegram runs, the agent API and both remote MCP
  transports) gains `wallet_buy_access`, `wallet_access_list`,
  `wallet_access_share` and `wallet_access_usage`, plus one tool per tool of a
  reviewed Access Adapter: `apify_search_actors`, `apify_fetch_actor_details`,
  `apify_call_actor`, `apify_get_actor_run` and `apify_get_dataset_items`.
  Their names, descriptions and argument schemas come from the adapter, never
  from the Merchant. All of them run without an approval card, headless runs
  included: buying and sharing sit inside the run's Spending Mandate, and
  calls spend credit that was already bought, bounded by the purchase amount,
  expiry, revocation, the rate cap and the Access Usage ledger. A workspace
  policy that denies a tool still wins. `wallet_buy_access` is hidden while
  the `wallet` switch is off; the other tools stay listed. A new purchase is
  callable on every replica at once, without re-registering anything.
- **Agnes tool names are reserved for MCP passthrough tools.** A passthrough
  tool cannot take the name of an Agnes tool, including the Purchased Access
  tools: `POST`/`PUT /api/admin/mcp-tools` answer `409 tool_name_reserved`,
  and a registry row that already holds such a name is skipped with a
  warning, so it can no longer replace the Agnes tool's schema or hide it
  from `tools/list`. A marketplace plugin can no longer supply an MCP server
  named `agnes-wallet`.
- **Web chat stops auto-approving Agnes tools when a config could
  impersonate them.** Before each session the native chat runner reads every
  MCP config the Claude CLI loads: the project `.mcp.json`, the project's
  `.claude/settings*.json`, and the user's `~/.claude.json` and
  `~/.claude/settings.json`. If one declares or enables a server named
  `agnes`, `agnes-delegation` or `agnes-wallet`, or cannot be parsed, every
  Agnes MCP tool asks for approval in that session, wallet tools included,
  and a headless run refuses them. The log names the file. A marketplace
  plugin can no longer supply a server under those names or `host`.
