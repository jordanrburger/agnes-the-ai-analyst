### Fixed
- **Security: an env-var reference saved through `/admin/server-config` can no
  longer read a server secret back.** The config loader resolved every `${VAR}`
  in the admin-writable `instance.yaml` overlay against the whole process
  environment, while the settings form and the audit diff mask only by key
  name — so a reference saved into an ordinary field such as
  `instance.subtitle` came back as the variable's value (the JWT signing key,
  the session secret, the vault key, the database password, …): in the
  editor, in the audit log and, for page-chrome and `connectors` fields, to
  every signed-in user. An overlay reference now resolves only in a credential
  field (a key the editor masks, such as `api_key` or `client_secret` — never
  an `*_env` name field or a boolean/numeric knob) outside `connectors`, and
  only for an env var on the new overlay allowlist; anything else stays
  literal text, and `POST /api/admin/server-config` rejects it with `422`
  naming the path. The static `config/instance.yaml` still resolves every
  reference.

### Changed
- **BREAKING** **`${VAR}` references in the `instance.yaml` overlay are
  allowlisted.** By default they resolve only for `ANTHROPIC_API_KEY`,
  `LLM_API_KEY`, `OPENROUTER_API_KEY` and `KEBOOLA_OAUTH_CLIENT_SECRET` — what
  `/api/admin/configure` seeds and the settings panel recommends. An overlay
  that references another env var, or references one outside a credential
  field, now serves the literal text and logs a warning naming the path: list
  a custom credential variable in `AGNES_CONFIG_OVERLAY_ENV_REFS` (it replaces
  the default list, so repeat the defaults you rely on), or enter a non-secret
  value literally. `agnes admin config export` no longer suggests a `${VAR}`
  for every value it omits.
