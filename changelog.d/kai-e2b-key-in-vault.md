### Added
- The Kai agent engine's E2B API key can be stored in the secrets vault: admins set, check and clear it through `/api/admin/kai/e2b-key` (the value is never returned or audited) or with `agnes admin kai e2b-key status|set|clear` and `agnes admin kai e2b-domain set`, and `python -m scripts.kai_e2b_key get|set` reads and writes it inside the container (`domain` prints the configured E2B domain).

### Changed

- **The Kai engine's E2B API key is entered in Server config, not in GCP Secret Manager.**
  It is stored in the Agnes secrets vault and read at boot; after entering or changing it, the
  operator applies it with `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply`, which restarts only the Kai engine.
  An existing instance must have its key entered in Server config before its next boot on this
  module, otherwise the engine starts with a placeholder key and its E2B sandbox turns fail.
  Storing the key or the domain requires the Postgres app-state backend: on DuckDB the save answers
  `501 requires_postgres_backend`. When `apply` cannot build the E2B sandbox template it exits 1
  without recreating the engine.
  The same panel has an **E2B domain** choice, one of the two E2B endpoints `e2b.dev` or
  `e2b-juliett.dev` (`PUT /api/admin/kai/e2b-domain`, stored in the instance config overlay as
  `kai.e2b_domain`); the sync helper writes it as `E2B_DOMAIN` next to the key, where it wins over
  the deployment's `kai_agent_env`. "Not set here" keeps the deployment's value.

### Removed

- **BREAKING** **The `kai_agent_e2b_key_secret` module input is retired.** Passing a non-empty value
  fails the plan; a per-instance value is ignored. This module version needs an Agnes image from the
  same release or later, which ships the sync helper and the `scripts.kai_e2b_key` CLI.
  An existing VM keeps the startup script it was created with (`ignore_changes` on
  `metadata_startup_script`), and this module version no longer grants the VM access to the Secret
  Manager secret, so moving an instance to it must replace its engine VM in the same apply (bump
  `vm_revision`); otherwise the old script fails reading the secret on the VM's next reboot.
