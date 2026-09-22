### Fixed
- **The daily TLS rotator no longer recreates the stack from a compose overlay
  chain of its own.** When a new certificate landed while Caddy was not running
  — the designed bring-up path on a corp-PKI VM, where the boot script leaves
  the `tls` profile inactive until certs exist — `scripts/ops/agnes-tls-rotate.sh`
  ran `docker compose up -d` against a hardcoded `base:prod:host-mount:tls`
  list. That omitted both Postgres overlays, so `app` and `scheduler` were
  recreated without `DATABASE_URL` (the overlay is the only source of it on a
  self-hosted install — `config/.env.template` ships it commented out), and it
  omitted every deploy-layer overlay. The chain now comes from the one shared
  resolver (`scripts/ops/agnes-compose-file.sh`), reconciled against
  `/opt/agnes/.env` exactly as `agnes-auto-upgrade.sh` does it. A missing
  resolver no longer blocks the `SIGUSR1` reload of an already-running Caddy —
  it only refuses the recreate. On a role-split (`docker-compose.mtier.yml`)
  chain the rotator now stands down entirely: TLS is terminated upstream of the
  base `caddy` service there, and that overlay leaves `depends_on` edges
  dangling under the `tls` profile, so no compose call over that chain is even
  valid. Because the recreate is project-wide, it now also carries the two
  lifecycle rules `agnes-auto-upgrade.sh` applies to every bare `up -d`: it
  re-asserts `--scale extraction-worker=$AGNES_EXTRACTION_WORKER_REPLICAS`
  rather than collapsing a multi-replica extraction lane to one container, and
  it brings the base stack up without the optional `docker-compose.kai-agent.yml`
  overlay before retrying the full chain tolerantly, so a failing engine
  migration can no longer leave Caddy down until someone notices. It also
  folds `COMPOSE_PROFILES` and the derived `apps` / `chat-docker-egress`
  profiles into explicit flags the way the boot script and the upgrade tick
  do — Compose ignores `COMPOSE_PROFILES` entirely once any `--profile` flag
  is passed, so a recovery that found Caddy and the apps-runner or egress
  proxy all down used to bring back only the base and TLS services.

### Changed
- **The upgrade tick now installs the TLS rotator onto the host**, alongside
  the self-update it already does for itself. `agnes-tls-rotate.sh` runs from
  `/usr/local/bin/`, which only the boot script ever wrote, so a fix to it
  waited for a reboot while the compose overlays and the shared resolver
  landed within five minutes. It is deliberately not part of `CONFIG_FILES`:
  those are hashed as container config, and a host-script change must not
  trigger a container recreate.
