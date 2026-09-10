### Changed
- **A new Snowflake connection now defaults to key-pair authentication**, and
  the password branch of the "Add data source" wizard says that Snowflake is
  phasing out single-factor password auth for service users. Only the
  new-connection default moved: an existing row that omits `auth_type` is a
  password row and still resolves as one.
- **`agnes admin connection add` creates a connection of any source type**, not
  only Keboola. `--config '<json>'` (or `--config-file <path>`, `-` for stdin)
  carries the type's own shape, pre-validated locally against the same spec the
  admin API runs, so a missing key names the whole shape instead of costing a
  round-trip for one sentence. `agnes admin connection specs [--source-type X]
  [--json]` lists what each type needs. Keboola's `--stack-url` shorthand is
  unchanged, and `--token` is now optional — prefer `agnes admin connection
  secret <id>`, which reads the credential from a hidden prompt instead of argv.

### Fixed
- **A Snowflake key-pair passphrase is stored per connection.** It used to go to
  the single instance-global `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE` secret while the
  private key itself was already per-connection, so adding a second key-pair
  connection with a differently-encrypted key overwrote the first one's
  passphrase — and that connection then failed to decrypt its key at attach
  time, surfacing later as a sync or query PEM error with nothing having warned
  anyone. The passphrase now has its own vault slot on the connection
  (`PUT /api/admin/source-connections/{id}/secret` with `kind="passphrase"`,
  `agnes admin connection secret <id> --kind passphrase`). Connections saved
  before this — and instances that set the passphrase in the environment — keep
  resolving from the old name, which stays as the fallback.
