### Added
- **Copilot chats can ask another agent and buy with the wallet.** With the
  `copilot_conversations` switch on, an agent on the Copilot engine can
  delegate a request to another agent and get its answer within the same turn,
  and has the full wallet tool set: `paid_fetch`, `wallet_status`,
  `wallet_discover` and the Purchased Access tools. The same approval, depth-1
  and one-per-turn limits and Spending Mandate apply as on the default engine,
  and a team channel refuses both, as it does on the default engine. See
  [Agent wallet](/documentation/agent-wallet).
