### Changed
- **The customer-instance module now configures the registry credential helper
  for `data_apps_runtime_image`** when it lives in Artifact Registry
  (`*-docker.pkg.dev`), the same way as for `kai_sandbox_image`. A VM can then
  pre-pull the data-app runtime from a private registry, for example the fleet's
  `agnes-releases` or `keboola-prod-artifacts/data-apps`, instead of the public
  `keboolapublic.azurecr.io`.
