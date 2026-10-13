### Fixed
- **Switching an artifact to shared live data now refuses an account that
  cannot read the data.** Before, the switch was accepted and every refresh
  then failed on access, so readers saw "No data yet" with no reason given.
  Switching to `shared`, or publishing a new version of a `shared` artifact,
  now checks that the backing service account can read every table the
  queries use, and answers `409 identity_cannot_read` naming the tables; the
  account picker on the Data panel marks an account that cannot read them.
  The fix is an admin's: grant the account a data package with those tables.
