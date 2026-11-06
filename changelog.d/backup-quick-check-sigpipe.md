### Fixed
- **The nightly Postgres backup check no longer fails on every run after `infra-v1.48.0`.** Under systemd,
  the check that lists a dump's contents reported a good dump as `pg=FAILED` and left it unverified. The
  dump itself was written. It reaches an instance with the next module version and a VM replacement.
