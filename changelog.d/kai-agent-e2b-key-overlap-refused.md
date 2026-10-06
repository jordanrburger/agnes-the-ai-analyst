### Changed
- **A per-VM E2B key that reuses another secret is refused at plan time.** The
  `customer-instance` module refuses an instance's `kai_agent_e2b_key_secret` that
  names a secret the module already grants for another purpose (`runtime_secret_env`,
  `runtime_secret_env_multiline`, `runtime_secrets`, the dispatcher, Datadog, an OAuth
  client, the engine JWT, the Artifacts object-store credentials, or the app's own
  jwt/session/postgres secrets), so the
  secret's read access is never owned by two grants at once.
