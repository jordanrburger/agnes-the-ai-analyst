### Fixed
- **Security: an env-var reference saved through `/admin/server-config` can no
  longer read a server secret back or send one to another consumer.** The
  config loader resolved every `${VAR}` in the admin-writable `instance.yaml`
  overlay against the whole process environment, while the settings form and
  the audit diff mask only by key name — so a reference saved into an ordinary
  field such as `instance.subtitle` came back as the variable's value (the JWT
  signing key, the session secret, the vault key, the database password, …):
  in the editor, in the audit log and, for page-chrome and `connectors` fields,
  to every signed-in user. An overlay reference now resolves only in a
  credential field (a key the editor masks, such as `api_key` or
  `client_secret` — never an `*_env` name field or a boolean/numeric knob)
  outside `connectors`, and only for an env var bound to that exact field, so
  a secret allowed for one field cannot be moved into another field whose
  endpoint the admin also controls. Anything else stays literal text, and
  `POST /api/admin/server-config` rejects it with `422` naming the path. The
  static `config/instance.yaml` still resolves every reference.

### Changed
- **BREAKING** **`${VAR}` references in the `instance.yaml` overlay are bound
  to specific fields.** By default they resolve only as `ai.api_key` →
  `ANTHROPIC_API_KEY`, `LLM_API_KEY` or `OPENROUTER_API_KEY`;
  `ai.anthropic_api_key` → `ANTHROPIC_API_KEY`; and `auth.keboola.client_secret`
  → `KEBOOLA_OAUTH_CLIENT_SECRET` — what `/api/admin/configure` seeds and the
  settings panel recommends. An overlay that references another env var, or
  references one from another field, now serves the literal text and logs a
  warning naming the path: bind a custom credential variable with
  `AGNES_CONFIG_OVERLAY_ENV_REFS` as `<dotted.key.path>=<ENV_VAR>` entries (it
  replaces the default bindings, so repeat the ones you rely on), or enter a
  non-secret value literally. A name another consumer class allows — a
  connector ATTACH token, a config-resolution secret, a git credential — is
  never bound, even when listed. `agnes admin config export` no longer suggests
  a `${VAR}` for every value it omits.
