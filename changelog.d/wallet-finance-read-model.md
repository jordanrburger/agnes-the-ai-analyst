### Internal
- **Agent Wallet finance read model (Postgres only).** A new
  `wallet_finance` repository pages purchase records by keyset position
  (reservation time or amount, ties broken by id, at most 200 rows a page),
  streams a complete export from one consistent snapshot, returns a
  purchase's technical details, and resolves people and agents by id at
  read time so a deleted account keeps its id and a renamed one shows its
  new name. It also searches funding users and the active people directory.
  No behaviour changes yet.
