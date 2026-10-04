### Added
- **Finance view of Spending Mandates.** `GET /api/v1/wallet/finance/mandates`
  lists every mandate for Agent Wallet managers and Finance Readers, with its
  usage in the window the limit is enforced over (the current UTC month for a
  monthly mandate, all time otherwise), what remains, and the limits that also
  bind it: the Funding User's remaining allowance, the per-purchase cap, the
  instance ceiling, per-merchant limits and the wallet's available balance.
  Results page with a cursor.
- **Revoking a mandate as a manager needs a reason.**
  `PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation` takes a
  required `reason` and answers the mandate before and after and what is still
  in flight under it; a mandate that has expired or is already revoked answers
  `409 mandate_not_active` with its actual status. The Funding User's own
  `DELETE /api/v1/wallet/mandates/{mandate_id}` keeps working and takes an
  optional `reason`.
- **People searches for the wallet.** `GET /api/v1/wallet/people` finds active
  people, the caller included, to assign an allowance to (managers signed in
  as themselves; agent and chat credentials are refused);
  `GET /api/v1/wallet/finance/funding-users` finds people who hold an
  allowance or funded a purchase, to filter records by (managers and Finance
  Readers).

### Changed
- **BREAKING** `GET /api/v1/wallet/allowances` now answers each person as a
  `user` reference (id, name, email, deleted) instead of `user_id`, `email`
  and `name`, names who set and who froze the allowance, adds this day's and
  month's used and pending amounts by reservation date, and is readable by
  Finance Readers. `PUT /api/v1/wallet/allowances/{user_id}` answers
  `{before, after, exposure}`, and freezing a person who is not frozen needs a
  `frozen_reason` (`422 reason_required`).
- **BREAKING** `DELETE /api/v1/wallet/mandates/{mandate_id}` is for the
  mandate's own Funding User only. An Agent Wallet manager or admin revoking
  another person's mandate gets `403 finance_revocation_required` and uses the
  finance revocation route with a reason instead.
- `agnes admin wallet` allowance commands and the wallet page's allowance
  section move to these shapes in the same release.
