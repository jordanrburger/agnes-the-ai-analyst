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
