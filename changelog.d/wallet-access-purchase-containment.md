### Changed
- **Wallet Purchases name their kind.** The finance purchase list
  (`GET /api/v1/wallet/finance/purchases`, its CSV export and the
  `wallet_purchases` MCP tool) now carries `kind` (`fetch` or `access`) and the
  size and SHA-256 of the delivered response. A purchase of Purchased Access
  keeps only that metadata: no response body, no response headers and no
  Merchant claim text beyond a success flag, a transaction hash and a known
  network. `paid_fetch` refuses an Access Adapter's purchase URL with
  `use_buy_access` and never replays an access purchase's response.
