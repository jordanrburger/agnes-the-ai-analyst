### Added
- **Purchased Access API and CLI.** An agent can buy prepaid access from a
  Merchant through an Access Adapter (`POST /api/v1/wallet/access`,
  `agnes wallet access buy`), within its Spending Mandate and behind the
  `wallet` switch. The credential stays on the server. The buying agent, or
  its Funding User, can share the access with `self`, groups or `everyone`
  (`agnes wallet access share`). Anyone the access is shared with can list it,
  read it and call its tools (`agnes wallet access list|show|call`) while the
  switch is off or the wallet is frozen. Managers and finance can read its
  Access Usage (`agnes wallet access usage`). An agent PAT may reach these
  routes. The `/agents` connection picker offers each usable Purchased Access
  as "Purchased access: <adapter> (expires …)". Postgres only: on the DuckDB
  app-state backend the routes answer `501 requires_postgres_backend`.
