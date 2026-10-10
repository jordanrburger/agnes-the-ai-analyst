# Agent Wallet purchase protocol (TLA+)

`WalletPurchase.tla` models concurrent wallet purchases, retries by idempotency key, the reconciler, the merchant, the chain and the admin writers; the action-to-code map, what it checks, what it leaves out, the bug it found and how to run it: [`docs/wallet-formal-model.md`](../../docs/wallet-formal-model.md).

    formal/run_tlc.sh formal/wallet
