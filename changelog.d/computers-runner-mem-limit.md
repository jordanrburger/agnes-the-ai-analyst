### Fixed
- **Data apps and chat sandboxes start again on an instance that runs Computers and sets a host memory reserve.** The
  Computers runner container had no memory limit, and with `data_apps.host_memory_reserve_bytes` above zero any
  running container without a limit made every new data app, data app job and docker chat sandbox fail with
  `host_memory_admission_unavailable`. The runner now has a 512 MiB limit, like the apps runner.
