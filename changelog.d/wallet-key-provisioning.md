### Added
- Experimental Agent Wallet: admins provision the operating key and chain RPC URL write-only through `PUT/DELETE /api/admin/wallet/key`, `PUT /api/admin/wallet/rpc-url` and `agnes admin wallet key|rpc|secrets` (human credential required, never MCP).
- Experimental Agent Wallet: finance sets per-user Spending Allowances (`PUT/GET /api/v1/wallet/allowances`, `agnes admin wallet allowance set|list`); users create, list and revoke Spending Mandates for an agent (`/api/v1/wallet/mandates`, `agnes wallet mandate create|list|revoke`). Human credential required, never MCP.
