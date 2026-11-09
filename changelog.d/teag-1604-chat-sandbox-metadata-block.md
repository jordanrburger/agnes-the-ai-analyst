### Fixed
- **Docker chat sandboxes can no longer reach the cloud metadata server, in any
  egress mode.** Under `chat.docker_egress_mode: open` a sandbox sat on a plain
  bridge and could reach `169.254.169.254`, which on a cloud VM can hand out
  the VM's service-account token. apps-runner now probes the sandbox network
  before it creates a sandbox and refuses the create
  (`sandbox_metadata_reachable`) while a metadata address still answers. A host
  without a metadata server, such as an on-prem one, is not affected. The host
  firewall rule from `scripts/ops/agnes-metadata-harden.sh` now covers the
  `agnes-apps` chat network and the IPv6 metadata addresses. It is installed
  at boot and re-applied on every `agnes-auto-upgrade` tick, which now also
  refreshes the helper from the image. If you use a custom
  `chat.docker_network` or have no auto-upgrade tick, run the helper for your
  network after `compose up`.
