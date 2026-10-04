### Internal
- **Purchased Access records for the Agent Wallet (Postgres only).** Migration
  `0188_wallet_purchased_access` adds `purchased_access`,
  `purchased_access_groups`, `access_credentials` and `access_usage`, and gives
  `wallet_purchases` a `kind` (`fetch` by default), an `access_credential_id`
  link and a `response_size`. The new `wallet_access_repo()` holds every state
  change behind a lock on the access row and a rotating operation token. No
  user-visible surface yet; on the DuckDB app-state backend the repository
  answers the typed `requires_postgres_backend`.
