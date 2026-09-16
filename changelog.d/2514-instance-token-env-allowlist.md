### Fixed
- **The instance-level `data_source.keboola.token_env` now goes through the
  same env-name allowlist as every other admin-writable secret reference.**
  That field holds the NAME of a server environment variable and its value is
  sent to `data_source.keboola.stack_url`, so two values an admin can edit in
  `/admin/server-config` decided which server secret left the process and to
  which host. Table discovery, the Keboola test-connection probe, the derived
  Keboola card and the sync pass now read the variable only when
  `is_config_secret_env_allowed` allows the name (`KEBOOLA_STORAGE_TOKEN`,
  `KBC_TOKEN`, `KBC_STORAGE_TOKEN`, plus anything in
  `AGNES_CONFIG_SECRET_ENVS` / `AGNES_REMOTE_ATTACH_TOKEN_ENVS`); a refused
  name is treated as unset and logged by name, never by value. The sync pass's
  per-connection branch gets the same use-time check the connection endpoints
  already had.

### Changed
- **`POST /api/admin/server-config` refuses a `*_env` field naming a variable
  its reader would not resolve, with a `422` that names the remedy.** Each
  field is held to its own consumer's allowlist rather than a merged one —
  `data_source.*` to `AGNES_CONFIG_SECRET_ENVS`,
  `extraction.anonymization.hmac_key_env` to `AGNES_ANONYMIZATION_HMAC_KEY`,
  `extraction.anonymization.llm.api_key_env` to the
  `AGNES_ANONYMIZATION_LLM_` prefix — so a name legal for one consumer cannot
  become legal for another. The free-form `connectors` section, which Agnes
  never resolves a name from, is untouched. An instance whose `token_env` names
  a variable outside the allowlist must add it to `AGNES_CONFIG_SECRET_ENVS`
  or move the credential into the vault.
