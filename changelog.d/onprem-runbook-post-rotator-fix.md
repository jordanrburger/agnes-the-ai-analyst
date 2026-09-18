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
