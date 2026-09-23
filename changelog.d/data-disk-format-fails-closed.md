### Fixed
- **A data disk carrying anything other than a bare ext4 could be reformatted
  at boot.** The startup script decided whether to format the persistent disk
  with `blkid "$DATA_DEV" | grep -q ext4` — a substring match over blkid's
  whole output, so a mere `LABEL` passed for a filesystem, and every answer
  that did not match, including a blkid that failed to run at all, counted as
  a fresh disk and got `mkfs.ext4 -F`. A disk holding XFS, a LUKS container,
  or an ext4 inside a partition (which leaves the raw device with only a
  partition table) was erased on every boot until it looked the part. A single
  low-level `blkid -p` probe now decides: exactly `ext4` and nothing else is
  mounted as-is, a device blkid recognises nothing at all on is formatted, and
  anything else stops the boot with the device and the tags in the log. `-p`
  also skips blkid's cache, which can answer for a stale device name and which
  reports a disk with colliding filesystem signatures as indistinguishable
  from an empty one. Because blkid exits 2 both for "nothing here" and for
  "could not read this device at all", the format path additionally reads a
  megabyte off the disk first: a disk throwing I/O errors no longer passes for
  a blank one. The `mkfs` drops `-F` with it. No instance in the fleet
  is in that state today: their disks are created empty and formatted by this
  same script. The exposure was a data disk restored from a snapshot of
  another origin, and the `customer-instance` module used outside this fleet.
