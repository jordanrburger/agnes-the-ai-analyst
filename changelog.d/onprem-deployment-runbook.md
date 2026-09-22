### Added
- **An ordered runbook for deploying on your own infrastructure**, at
  [`docs/on-prem-deployment.md`](docs/on-prem-deployment.md). It walks the
  Docker Compose path in phases — host preparation, secrets, bring-up, TLS from
  an internal CA, auth, the skill repository, analyst workstations, a
  verification checklist — and leads with the traps that fail *silently* off the
  managed path: a partial `COMPOSE_FILE` chain (which resolves the app service
  to no image at all and moves both data paths onto boot-disk volumes), `/data`
  ownership (uid 999 for the app, uid 70 for Postgres, and why a blanket
  recursive chown must never cross the two), Caddy started before its
  certificates exist, `auth.providers: []` failing open in raw YAML, and `chat:`
  written to the static config where it is inert. Closes with an egress
  inventory suitable for a security review. Phases 1-3 and most of the
  verification checklist were exercised against a live stack.
  [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) §2 remains the reference for the compose
  syntax and now links to it.

### Fixed
- **Marketplace and initial-workspace PAT storage was documented as plaintext
  when it is vaulted.** Six operator-facing passages said those tokens live in
  `${DATA_DIR}/state/.env_overlay`; with `AGNES_VAULT_KEY` set — the normal
  case — `persist_overlay_token` Fernet-encrypts them into `system_secrets`
  instead, the overlay file is the keyless fallback, and a malformed key refuses
  the write rather than downgrading to plaintext. `marketplace.md` now describes
  all three key states and the rest point at it. The operationally harmful one
  was `PLATFORM_SETUP.md`'s "rotate PATs: update `.env_overlay`": on a vaulted
  instance the boot-time file load is overwritten by the vault sweep, so that
  edit silently rotates nothing — it now says to rotate through the admin UI or
  `PATCH /api/marketplaces/{id}`.
