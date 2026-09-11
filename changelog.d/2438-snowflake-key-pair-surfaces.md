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
  unchanged; the credential is optional here and never travels on argv (see the
  BREAKING note below).
  A credential is refused for a source type that has no slot of its own (a
  BigQuery connection authenticates instance-wide), and storing one anyway with
  `agnes admin connection secret` warns instead of reporting a success that
  authenticates nothing.
- **BREAKING** `agnes admin connection add --token <value>` is removed. A secret
  on argv is readable by every process on the host (`ps`, `/proc/<pid>/cmdline`,
  shell history, CI logs), which the security playbook bans outright. Pass
  `--token-env <NAME>` to read it from an environment variable or
  `--token-file <PATH>` (`-` = stdin) to read it from a file — only the name or
  the path goes on argv — or omit it and run `agnes admin connection secret <id>`,
  which takes it from a hidden prompt. A script still passing `--token` fails
  with those three options named. `--stack-url` is unchanged.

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
  resolving from the old name, which stays as the fallback. This covers the
  remote-ATTACH path too (`rebuild` / re-attach), which resolves the passphrase
  by `token_env` rather than by connection.
- **A Snowflake connection's own credential wins over the instance-wide one.**
  The remote-ATTACH path resolved the shared `SNOWFLAKE_PASSWORD` /
  `SNOWFLAKE_PRIVATE_KEY` secret first, so on an instance that has one, a
  connection carrying its own credential attached with the shared one — it could
  authenticate as something other than itself, and rotating its credential
  changed nothing until the shared secret was cleared too. The connection's slot
  is now consulted first, matching every other consumer.
- **Remote Snowflake tables work with a wizard-created connection.** The
  remote-ATTACH replay path resolved a `_remote_attach` row's `token_env` only
  from the environment and the instance-wide secret vault, never from the
  connection's own slot — so a connection whose credential the wizard stored
  resolved to no token and the ATTACH was skipped, for password and key-pair
  alike, and every `query_mode='remote'` Snowflake row returned nothing.
- **Rotating a Snowflake key to an unencrypted one drops its passphrase.** The
  wizard left the old passphrase behind, so the next attach handed a passphrase
  to an unencrypted PEM and failed. The passphrase is now written with the key
  it belongs to; a coordinate-only edit leaves it untouched. A blank passphrase
  is stored as an explicit "this key is not encrypted" rather than as an absent
  setting — absence still means "fall back to `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`",
  which on an instance that has one set would otherwise reintroduce the failure.
  `agnes admin connection secret <id> --kind passphrase` accepts a bare Enter.
- **A failed key rotation in the wizard no longer leaves an undecryptable
  connection.** The passphrase is written before the key, so a passphrase
  failure changes nothing and the connection keeps working on the key it had;
  if the key write is the one that fails, the error names that state instead of
  reporting a bare "save failed".
- **A credential read from a file or an environment variable keeps its
  surrounding spaces.** `agnes admin connection secret --from-file` and
  `agnes admin connection add --token-file/--token-env` trimmed them, so a key
  encrypted with `" secret "`, or a Snowflake password containing a space, was
  stored as something else and then failed to load or authenticate. One rule
  now, for every kind and every source type: a file loses only its terminal
  line ending, and an environment variable is used verbatim.
- **`agnes admin connection add` refuses `--config-file -` together with
  `--token-file -`.** A process has one input stream, so the config read
  consumed all of it and the credential came back empty — the connection was
  never created and the error blamed the empty `-`.
- **The wizard shows whether a connection stores a key passphrase**, and warns
  that saving a new private key with the box empty records the new key as
  unencrypted — the passphrase belongs to the key it was saved with. A
  connection reports the slot as `passphrase_state`
  (`absent` | `unencrypted` | `set`), since a key explicitly recorded as
  unencrypted is neither "has a passphrase" nor "said nothing".
- **A failed authentication-mode switch puts `auth_type` back.** The config is
  saved before the credential, so a credential write that failed mid-switch left
  the row calling itself key-pair while its slot still held the password — which
  the resolver then parsed as a PEM. The wizard now restores the previous mode,
  and says so if that restore itself fails.
- **`agnes admin connection add` warns when a new connection will never be
  consulted.** Snowflake, Databricks and BigQuery resolve settings from the
  DEFAULT row, so a non-default one of those types is listed and ignored;
  creating one without `--default` no longer reports plain success. Keboola and
  SharePoint are unaffected — both resolve an explicitly identified connection.
- **Switching a Snowflake connection's authentication mode requires the new
  credential.** The wizard showed one "credential stored" badge for both modes
  (the row has a single slot), so flipping the dropdown saved
  `auth_type=key_pair` while the slot still held the password — which the
  resolver then handed to the key-pair path as a private key, and symmetrically
  the other way.
- **A connection config cannot carry a credential value.** `config` is stored in
  the clear and, via `agnes admin connection add --config`, travels on argv, so
  fields like `password` / `private_key` / `client_secret` are refused for every
  source type. Secret-ref NAMES (`*_env`) are unaffected — they are the
  supported way to point at a credential.
- **An undecryptable passphrase slot no longer falls back either.** A stored
  passphrase that cannot be decrypted (rotated `AGNES_VAULT_KEY`) read as an
  absent slot, which re-enabled the instance-wide fallback the previous fix
  closed for read *errors*.
- **A vault read error no longer selects the instance-wide passphrase.** A
  failed slot lookup was treated as "this connection has no passphrase", which
  enabled the legacy fallback — so a transient error handed a connection's key a
  passphrase that plausibly belongs to another one. Only a confirmed absence
  falls back now; a read failure is logged and resolves to no passphrase.
- **`GET /api/admin/source-connections` reports the passphrase slot.** The list
  endpoint's batched annotator omitted `has_passphrase_secret`, so a collection
  response hid a slot the single-connection response reported.
