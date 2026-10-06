### Changed
- Each Agent Wallet network keeps its own chain RPC URL: `agnes admin wallet rpc set --network base|base-sepolia` (`PUT /api/admin/wallet/rpc-url` with `network`, default the configured `wallet.network`), and `agnes admin wallet secrets` shows which networks have one. Every wallet, including a retired one still settling, is reconciled and signs on its own network's RPC. An existing single URL keeps serving Base Sepolia.
- An RPC URL that points at the wrong chain no longer halts the wallet: that network's wallets are skipped and reported, admins get one notice naming the network, and a purchase is refused with `chain_unavailable` before signing, its hold released.
- Setting the wallet key on a different network is refused with `409 purchases_in_flight` while the live wallet still has reserved or signed purchases.

### Added
- `agnes admin wallet resume-scan` (`POST /api/v1/wallet/resume-scan`) resumes halted wallet reconciliation after someone checked the chain; the next run re-validates it. While a wallet is halted every new purchase is refused with `wallet_halted`.
