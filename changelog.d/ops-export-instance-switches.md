### Added
- **The ops export now sends the instance's feature switches.** A new daily snapshot table `instance_switches` carries one row per switch with its configured value, its default and where the value comes from (admin settings, `instance.yaml`, an environment variable, the experience preset or the default), so the operator reads switch state across instances from the ops export instead of from each instance. Switch values only; see [Ops export](/documentation/ops-export).

### Fixed
- **A number switch set to an infinite value in `instance.yaml` falls back to its default** instead of failing the admin feature-flags page and the switch export; the same holds for a number chat setting.
