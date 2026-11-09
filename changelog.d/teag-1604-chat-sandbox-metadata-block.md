### Fixed
- **Docker chat sandboxes can no longer reach the cloud metadata server, in any
  egress mode.** Under `chat.docker_egress_mode: open` a sandbox sat on a plain
  bridge and could reach `169.254.169.254`, which on a cloud VM can hand out
  the VM's service-account token. apps-runner now installs blackhole routes for
  the IPv4 and IPv6 metadata addresses inside every new sandbox's network
  namespace before the sandbox's runner starts, which the sandbox cannot
  remove, and checks that they hold. If they do not, it removes the sandbox
  and refuses the create (`sandbox_metadata_guard_failed`,
  `sandbox_metadata_reachable`). A sandbox created before this release is
  respawned fresh instead of resumed, and one left running is removed by the
  orphan sweep once it is older than two minutes and no live chat holds it. This needs
  no firewall from the deployment, and an on-prem host without a metadata
  server is not affected. As a second layer, the host firewall rule from
  `scripts/ops/agnes-metadata-harden.sh` now covers the chat sandbox
  network (`agnes-apps` and the configured `chat.docker_network`) whether or
  not data apps are on, and the IPv6 metadata addresses. It is installed at boot and
  re-applied on every `agnes-auto-upgrade` tick, which now also refreshes the
  helper from the image.
