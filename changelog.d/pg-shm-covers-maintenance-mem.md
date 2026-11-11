### Fixed
- **The nightly backup restore check no longer fails on VMs with 32 GiB of RAM
  or more.** Postgres' `/dev/shm` was sized at 2% of RAM, below
  `maintenance_work_mem` (RAM/16), so a parallel HNSW index build, in the restore
  check, a migration or a reindex, failed with "could not resize shared memory
  segment ... No space left on device". `/dev/shm` is now
  `maintenance_work_mem + 2% of RAM`; existing VMs pick it up on their next boot.
