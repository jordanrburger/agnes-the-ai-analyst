### Fixed
- **Agents on the default kai engine can now use the Agent Wallet.** The
  purchase, mandate-status and discovery tools existed only on the native
  runner, so an agent on the `kai-agent` engine could not buy anything. They
  are now MCP foundation tools (`wallet_paid_fetch`, `wallet_status`,
  `wallet_discover`, listed while the `wallet` switch is on), a purchase runs
  without an approval card in interactive and headless runs because the
  Spending Mandate is the approval, and an unrestricted agent run by its owner
  is recognised as the spender instead of being refused with
  `wallet_requires_agent`. A person's own token is still refused.
