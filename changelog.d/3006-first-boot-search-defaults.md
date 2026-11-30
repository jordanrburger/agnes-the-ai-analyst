### Changed
- **A new instance starts with better search on.** A VM created from the instance module now writes `features.better_search` as `true` into its first `instance.yaml`. Existing instances keep their own values, `features.bge_m3_default` is not seeded, and an admin can change both in `/admin/server-config`.
