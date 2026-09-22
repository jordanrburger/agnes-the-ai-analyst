### Added

- **A module caller can pin the VM's boot image instead of riding the moving
  Ubuntu LTS family.** `boot_image` is a new optional input on the
  `customer-instance` module's boot disk, as `<project>/<image>` or
  `<project>/<family>`. The default is unchanged —
  `ubuntu-os-cloud/ubuntu-2404-lts-amd64` — so every existing caller keeps
  today's behavior: the provider resolves the family to whatever image is
  newest when the VM is created and does not follow it afterwards. Setting an
  exact image instead pins the operating system; changing the value replaces
  the VM.
