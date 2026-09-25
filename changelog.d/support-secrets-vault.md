### Added
- **The support mirror's two shared secrets can now live in the server vault,
  and its other settings are editable in `/admin/server-config`.**
  `AGNES_SUPPORT_INTAKE_SECRET` and `AGNES_SUPPORT_PUSH_SECRET` resolve from
  the environment first, then from the encrypted vault (rows
  `support/intake_secret` and `support/push_secret`), and are read on every
  request, so a write takes effect without a restart. Set them in the new
  *Support mirror secrets* card, with `agnes admin support-secret
  status|set|clear`, or through `GET`/`PUT`/`DELETE
  /api/admin/support-secrets[/{name}]` (admin-only, write-only: no endpoint
  returns a value; a value shorter than 32 characters is refused with a 400
  instead of being stored and read as unset). An environment variable of the
  same name still wins: a `PUT` for a secret the environment sets stores it
  staged and answers `active: false`, so it can be put in place before the
  variable is removed, and the card disables that input instead of reporting a
  rotation that changed nothing. `support.intake_url`, `support.cutover_at` and
  `support.retry_interval` are a new *Support mirror* section of the
  server-config editor; a field an `AGNES_SUPPORT_*` variable sets renders
  read-only, `retry_interval` must be a whole number of minutes (a multiple
  of 60 seconds, since the scheduler runs on whole minutes), and the secret
  keys are refused there because they are never
  read from `instance.yaml`. This matters on hosts that rewrite their env file
  at every boot, where a hand-set secret disappeared at the next boot and
  switched the mirror off. The scheduler still registers the retry job, and
  its cadence, when it starts.

### Changed
- **The support bundle and `agnes doctor` report a vault-held secret as
  present** (the support secrets, the Slack tokens, the datasource token), instead of reading the environment alone and
  calling a working secret absent, and say where each support secret resolves
  from (`support_mirror.secret_sources`: `env` / `vault` / `unset`). A vault
  row the current `AGNES_VAULT_KEY` cannot decrypt reads `vault` there, as it
  does in the admin card, not `unset`.
