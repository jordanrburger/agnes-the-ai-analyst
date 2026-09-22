### Fixed
- **Growing `data_disk_gb` now reaches the filesystem.** The startup script
  formatted a fresh data disk and never resized an existing one, so the extra
  capacity of an in-place disk grow stayed invisible to the application — and
  to `plan`, `apply` and the health check — with a replaced VM inheriting the
  old size too. Every boot now runs `resize2fs` against the data device after
  mounting it. The resize is online, so a mounted `/data` with containers
  writing to it grows without an outage; it is deliberately not fatal,
  because a filesystem merely smaller than its device is not worth a failed
  boot. The VM resource ignores startup-script changes, so an existing VM
  picks this up on a replacement — or immediately from
  `resize2fs /dev/disk/by-id/google-data` run on the VM.
