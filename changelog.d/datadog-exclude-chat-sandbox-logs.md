### Fixed
- **Chat content no longer reaches Datadog through sandbox container logs.** The Datadog agent
  collected the stdout of `agnes-chatsbx-*` containers, whose frames carry assistant text, tool
  arguments and tool results. The bundled Terraform module now excludes those containers from log
  collection, so their stdout and stderr stay on the VM. A running VM picks this up only when it is
  recreated, see `docs/datadog-logging.md`.
