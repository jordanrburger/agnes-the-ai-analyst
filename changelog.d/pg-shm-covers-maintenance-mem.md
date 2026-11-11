### Fixed
- **The nightly backup restore check no longer fails on VMs with 32 GiB of RAM
  or more.** Postgres' `/dev/shm` was sized at 2% of RAM, below
  `maintenance_work_mem` (RAM/16), so a parallel HNSW index build, in the restore
  check, a migration or a reindex, failed with "could not resize shared memory
  segment ... No space left on device". `/dev/shm` is now
  `maintenance_work_mem + 2% of RAM`. The startup script is not re-applied to a
  running VM, so an existing VM gets it only when it is replaced after adopting
  the module release.
