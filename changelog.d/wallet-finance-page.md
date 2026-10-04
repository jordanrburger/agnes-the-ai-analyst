### Added
- **A Wallet page at `/wallet` for finance.** Admins and holders of the Agent
  Wallet grant get a "Wallet" item in the side rail (and a "Wallet" row
  in the admin navigation) while the `wallet` switch is on, or once a wallet
  has ever been provisioned; everyone else gets neither, and the page answers
  403. Purchases filter by a date range, link each transaction on its own
  wallet's network, and say when the table or the CSV is capped; unblocking or
  demoting a merchant asks for a confirmation; allowances are set and listed by
  email. Behind it, `GET /api/v1/wallet/notices`
  (`agnes admin wallet notices`) lists every Agent Wallet notice, delivered or
  not, newest first and page by page (`before`, `before_id`; `--before`, `--before-id`; "Load older" on the page), as the lasting record of alerts that in-app delivery and
  email may have missed, and `GET /api/v1/wallet/merchants` now carries each
  Merchant's settled spend today and this month plus its outstanding amount.
  `GET /api/v1/wallet/finance/purchases` takes `until` (`agnes admin wallet
  purchases --until`) and returns each purchase's `network`; `PUT
  /api/v1/wallet/allowances/{user_id}` and `agnes admin wallet allowance set`
  accept an email, and `GET /api/v1/wallet/allowances` returns each person's
  email and name.
- **User guide.** The Agent Wallet page now documents the Wallet page, setting
  up a Finance group and what a finance agent can do.

### Changed
- **A person who tries to buy with the Agent Wallet is told how to do it.** The
  `wallet_requires_agent` refusal now explains that only an agent can buy (use
  an agent token from the agent's Spending section on `/agents`, or ask the
  agent in chat), and `agnes wallet buy` prints the same hint. The
  `wallet_overview` and `wallet_purchases` MCP tools now say they are for
  finance and point an agent at `wallet_status` for its own budget.
- **Chat names the agent's wallet steps in plain words.** The steps read
  "Search paid services (x402 catalog)", "Buy with company wallet" and "Check
  my spending budget" instead of the raw tool names (in the web chat, the
  `agnes chat` transcript export and the MCP tool titles); the tools keep their
  names.
