### Added
- The Agent Wallet can run on Base mainnet with real USDC. `wallet.network` in `/admin/server-config` (`base-sepolia`, the default, or `base`) chooses the network of the wallet created at the next `agnes admin wallet key set|generate`; the live wallet keeps its own network, and its purchases and reconciliation always use it. An unsupported value is refused on save.
