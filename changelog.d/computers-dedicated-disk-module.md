### Added
- **The instance module can attach a separate disk for Computers.**
  `computers_disk_gb` on `prod_instance` or a `dev_instances` entry of
  `infra/modules/customer-instance` creates a pd-balanced disk and attaches it
  as `/dev/disk/by-id/google-agnes-computers`, without replacing the VM, so an
  operator can move the Incus pool `agnes` off its 24 GiB file on the boot disk
  (`docs/computers.md` → *Move the pool to a dedicated disk*). The default, 0,
  attaches nothing.
