### Fixed

- Template repository: a repository that never set an auto-sync schedule now shows the default daily 03:30 run instead of "Disabled", and the link dialog starts on that default. The admin API keeps `sync_schedule: ""` (disabled) apart from `null` (default) and reports the default in `sync_schedule_default`.
