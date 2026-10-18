### Added
- **`GET /api/version` reports `config_hash`.** A sha256 over the host config
  files the instance's stack runs (compose files, `Caddyfile`, helpers), or
  `unknown` when none was recorded. The boot startup script and
  `agnes-auto-upgrade.sh` write it to `<state dir>/config-hash` with one shared
  definition (`agnes_config_hash` in `scripts/ops/agnes-compose-file.sh`), and
  `docs/RELEASING.md` shows how to compute a release's expected value from its
  image. It lets the fleet check by machine that an instance runs a given
  release's config before parallel Alembic heads are switched on (#4400).
