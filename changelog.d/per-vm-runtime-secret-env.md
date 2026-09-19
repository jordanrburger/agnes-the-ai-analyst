### Added

- **A secret can be mapped into one VM's `.env` instead of the whole fleet's.**
  `runtime_secret_env` is now also a per-VM field on the customer-instance
  module's `prod_instance` / `dev_instances`, merged over the module-wide map
  for that instance only. Until now the map was a single input for every VM a
  module call builds, so turning a feature on for one dev box meant turning it
  on for production too, under one shared credential — which is why an
  operator's only option was to hand-append the line to `/opt/agnes/.env` on
  the VM, where the startup script's every-boot rewrite silently drops it at
  the next reboot. It scopes which VM *holds* the value, not which may read
  the secret: every VM in a module call shares one service account, so the
  `secretAccessor` grant stays module-wide and a per-VM SA remains tracked
  separately. A per-VM entry overrides by secret name; pointing one at an env
  var the module-wide map already writes is refused at plan time rather than
  resolved, because the two would otherwise be ordered by the secret names
  alone. Startup-script-owned, so it lands on VM recreate rather than on
  apply.
