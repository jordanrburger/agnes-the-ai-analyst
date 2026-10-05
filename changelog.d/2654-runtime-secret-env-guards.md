### Fixed

- **A runtime secret map that would corrupt a VM's `.env` or fail the apply is
  now refused at `terraform plan`.** The customer-instance module's
  `runtime_secret_env` (module-wide and per-VM) and
  `runtime_secret_env_multiline` share one `/opt/agnes/.env` namespace, and
  three configurations that looked valid were not caught until boot or apply:
  one destination named after another's `_QUOTED` escape helper
  (`TOKEN` beside `TOKEN_QUOTED`, which let one secret's raw value land on the
  other's line), a destination that is not a shell identifier
  (`^[A-Za-z_][A-Za-z0-9_]*$`), and a map entry naming a secret the module
  itself creates and grants (the generated JWT, session and Postgres secrets,
  and the Artifacts HMAC pair when it is on), which declared the same IAM
  binding twice and failed with "already exists". Each now fails on the VM
  with an error naming the offending destinations or secrets and the fix. No
  caller change is needed for a configuration that already planned cleanly.
