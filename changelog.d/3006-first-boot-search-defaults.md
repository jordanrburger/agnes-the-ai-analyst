### Changed
- **A new instance starts with better search on.** A VM created from the instance module now writes `features.better_search` and `features.bge_m3_default` as `true` into its first `instance.yaml`. Existing instances keep their own values, and an admin can change both in `/admin/server-config`.
