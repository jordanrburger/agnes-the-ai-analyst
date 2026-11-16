### Added
- **The customer-instance module can cap Postgres and Caddy memory.** It takes
  optional per-VM `postgres_mem_limit` and `caddy_mem_limit`, so a VM with
  `data_apps.host_memory_reserve_bytes` above zero can bound the Postgres
  side-car and Caddy and still start chat sandboxes and data apps. Empty, the
  default, keeps them unbounded.
