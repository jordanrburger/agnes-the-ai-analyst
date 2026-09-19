### Changed
- **The on-prem runbook's TLS phase now matches the fixed rotation script.**
  [`docs/on-prem-deployment.md`](docs/on-prem-deployment.md) previously
  hand-seeded the key, CSR and bring-up certificate with `openssl` and installed
  `agnes-tls-rotate.sh` only once Caddy was up — a workaround for the rotator
  recreating the stack from a hardcoded compose chain. Now that it resolves that
  chain from the shared resolver and refuses to recreate rather than guessing,
  running it before Caddy is the designed path again, so Phase 4 is back to: set
  the `TLS_*` keys, install the script, run it once.

### Added
- **The on-prem runbook now seeds `${STATE_DIR}/instance.yaml`, without which it
  silently lost the Postgres backend.** `docker compose` reads `COMPOSE_FILE`
  from `.env`, but the shared resolver decides the app-state backend by reading
  `backend:` out of the *writable state overlay* — and with that file absent its
  reconciliation discards the Postgres overlays the `.env` carries, because they
  are resolver-managed. Measured: an absent overlay plus the runbook's own
  five-file candidate reconciles to `base:prod:host-mount`. The first TLS
  rotation would therefore have recreated `app` with no `DATABASE_URL`,
  continuing app-state in DuckDB while existing rows stayed in Postgres. The
  Terraform module seeds this file for the same reason; the runbook now does too,
  and Phase 4 gates the rotator behind an assertion that both overlays resolved —
  a check that only printed a warning would still have run the rotator when the
  block was pasted.
- **`COMPOSE_PROFILES` and `--profile` do not combine, and the on-prem runbook
  now says so with measurements.** A flag *replaces* the variable; multiple flags
  *union*. On a TLS instance one `docker compose --profile apps up -d` therefore
  drops `caddy` out of the project, and `up -d` converges the project — taking
  the TLS terminator down with it. The runbook uses the variable throughout and
  flags the mixing hazard, noting that the Terraform module and
  [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) use flags instead.
- **How a host-script fix actually reaches an on-prem host.** Re-extracting the
  host bundle refreshes `/opt/agnes/agnes-tls-rotate.sh`, but the systemd timer
  runs the copy in `/usr/local/bin/`. A managed VM's upgrade tick self-updates
  both out of the pinned image; an on-prem host has no tick, so the operator
  re-runs the install line. Stated in both Phase 4 and the upgrade section.
