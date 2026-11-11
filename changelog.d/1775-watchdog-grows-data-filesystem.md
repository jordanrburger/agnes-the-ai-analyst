### Added
- **The host watchdog grows the `/data` filesystem when its disk is enlarged.**
  Raising `data_disk_gb` used to leave the ext4 at the old size until a reboot,
  and a VM created by an older module version never grew it at all. On every
  tick the watchdog now runs `resize2fs` online when the device is more than
  64 MiB larger than the filesystem, reports it as an info line, and raises
  `DISK-GROW` (marker `disk-grow`) when the resize fails. It reaches an
  instance with the next module version and a VM replacement; a running VM
  created by an older version is not helped and still needs a manual `resize2fs`.
