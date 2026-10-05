### Added

- Agent Wallet: five read-only MCP tools for finance. `wallet_spend_trend` reads daily spend against the previous period, `wallet_top_spend` ranks Merchants, Funding Users or agents by spend, `wallet_agents` searches the agents to filter by, `wallet_mandate` reads one Spending Mandate, and `wallet_notice` reads one notice with its workflow state. None of them changes a control. Acknowledging or resolving a notice and changing notification settings stay human-only and have no tool.
- Agent Wallet: the "Explain this" prompt for a notice now tells the agent to read the notice with `wallet_notice`.
