### Added
- **Per-VM E2B key for the embedded engine.** The `customer-instance` module accepts
  `kai_agent_e2b_key_secret` on each instance, so one VM's chat sandboxes can run in
  a different E2B team than the rest of the module call. An empty value keeps the
  module-wide `kai_agent_e2b_key_secret`; the VM service account is granted read
  access to every per-VM key secret of a VM that runs the engine. Like the other
  startup-script-owned engine settings, it reaches an existing VM only when the
  VM is replaced (`terraform apply -replace`), not on a reboot.
