### Internal
- **Agent Wallet finance read model (Postgres only).** A new
  `wallet_finance` repository pages purchase records by keyset position
  (reservation time or amount, ties broken by id, at most 200 rows a page),
  streams a complete export from one consistent snapshot, returns a
  purchase's technical details, and resolves people and agents by id at
  read time so a deleted account keeps its id and a renamed one shows its
  new name. It also searches funding users and the active people directory.
  Current figures (ledger balance, pending, signed, available) come from one
  snapshot, and available is unknown rather than zero for a wallet without
  ledger entries. Period cash is dated by the chain, discloses entries dated
  only by recording time, never subtracts current pending, and bridges
  reservation-date usage to chain-date cash. Mandate usage follows
  enforcement: a monthly mandate reports the current UTC month with its
  bounds, any other its lifetime, and a mandate's effective limits list the
  allowance, merchant limits and wallet availability beside it. Signals for
  overdue settlements, unexplained outflows and per-merchant counts are read
  from the same repository. No behaviour changes yet.
