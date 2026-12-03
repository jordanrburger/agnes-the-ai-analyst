### Fixed
- **Computers on a server with a dedicated Computers disk keep their files when
  the server is replaced.** The host now sets the pool up on that disk by itself
  and brings the computers back from it; a disk holding anything else is left
  untouched. A server that upgrades manually now sets Computers up too;
  an existing one gets this when its VM is next replaced.

### Changed
- **The Computers disk is no longer protected from deletion in Terraform.** It
  works like the data disk, without daily snapshots. Only grow it: a smaller
  `computers_disk_gb`, or 0, makes Terraform delete the disk with every
  computer's home folder on it, so move the homes off first.
