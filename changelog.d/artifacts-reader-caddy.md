### Fixed
- **The Artifacts reader host is now reachable behind the bundled proxy.** The
  shipped `Caddyfile` had no site for `artifacts.host`, so on every
  `tls_mode = "caddy"` deployment the reader host answered nothing, and a hand
  edit on the VM was reverted by the next auto-upgrade. A new optional site
  block, enabled by `AGNES_ARTIFACTS_HOST` in `.env`, gets its own Let's
  Encrypt certificate, proxies to the same app and leaves the reader host's
  framing and content headers to the app. Unset, it is inert. Setting only
  `artifacts.host` in `instance.yaml` does not reach the proxy — see
  `docs/artifacts.md` → *DNS and TLS*.

### Added
- **The `customer-instance` Terraform module turns Artifacts on end to end.**
  With `artifacts_enabled`, every VM that resolves a reader host gets
  `AGNES_ARTIFACTS_ENABLED`, `AGNES_ARTIFACTS_HOST` and the object-store
  settings written into its `.env`, so no `instance.yaml` edit is needed. The
  module-wide `artifacts_host` applies to the prod VM only; a dev VM opts in
  with its own `dev_instances[].artifacts_host`. Each VM stores its objects
  under its own prefix (`agnes/artifacts/<vm name>`) in the shared bucket. A
  new `artifacts_hosts` output lists the host per VM. Plan fails when two VMs
  claim one host or a host equals the VM's `domain`.
