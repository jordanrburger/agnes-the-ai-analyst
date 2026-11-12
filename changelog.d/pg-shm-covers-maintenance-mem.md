### Fixed
- **The nightly backup restore check no longer fails on a parallel index
  build.** Postgres' `/dev/shm` was sized at 2% of RAM, below
  `maintenance_work_mem` (RAM/16, capped at 4 GiB) on every VM between about
  4 GiB and 200 GiB of RAM, so a parallel HNSW index build, in the restore
  check, a migration or a reindex, could fail with "could not resize shared
  memory segment ... No space left on device". `/dev/shm` is now
  `maintenance_work_mem + 2% of RAM`, floored at 256 MiB. The startup script is not re-applied to a
  running VM, so an existing VM gets it only when it is replaced after adopting
  the module release.
