### Fixed
- **Computers in the btrfs pool on the dedicated Computers disk keep their files
  when the server is replaced.** A host without a pool now sets one up on that disk by
  itself and brings the computers back from it; a disk with another
  filesystem it recognizes is left untouched. A pool already on the boot disk stays there and is lost with the
  server: check where it is with `incus storage show agnes` (a source
  under `/var/lib/incus/disks` is the boot disk) and take a disk snapshot before you replace
  the server (`docs/computers.md`). A pool made by hand with ZFS is not brought back. A server that upgrades manually now sets Computers up too;
  an existing one gets this when its VM is next replaced.

### Changed
- **The Computers disk is no longer protected from deletion in Terraform.** It
  works like the data disk, without daily snapshots. Only grow it: a smaller
  `computers_disk_gb`, or 0, makes Terraform delete the disk with every
  computer's home folder on it, so take a disk snapshot first.
