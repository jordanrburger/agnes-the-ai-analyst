### Added
- **Purchased Access views name the manager.** `AccessView` gains `manager_user_id`
  (the owner who manages sharing and renewal), the finance access view gains
  `manager_user_email` and `manager_user_name`, and each generation reports its
  `payer_user_id` and `spent_by_user_id`. `funding_user_id` keeps meaning the payer,
  now of the access's current generation. `agnes admin wallet access list` prints
  `payer=` and `manager=`, and the finance `funding_user_id` filter matches accesses
  the person paid for in any generation. Nothing changes for anyone yet: the manager,
  the payer and the spender are the same person until shared buyer agents land.

### Changed
- Purchased Access expiry and low-balance notices are addressed to the access's
  manager. Wallet grant holders still receive the low-balance notice.

### Internal
- Migration `0232_wallet_spender_identity` (Postgres only) splits the person who
  triggered a purchase from the person whose budget paid for it and the person who
  manages the access: `wallet_purchases.spent_by_user_id`,
  `purchased_access.manager_user_id` (renamed from `funding_user_id`),
  `access_credentials.payer_user_id` (renamed), `spent_by_user_id` and `mandate_id`.
  Purchase and credential idempotency keys, and the duplicate-intent window, are
  scoped to the spender. `WalletCaller.funding_user_id` and `Spender.funding_user_id`
  became `spender_user_id`.
