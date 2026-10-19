### Added
- Portable, release-bound native chat migration helpers with verified backups, complete workspace imports and controlled provider reconciliation through persisted admin settings.
- An optional shared host memory admission budget for native chat sandboxes, local engine sandboxes and hosted data apps, including paused containers.

### Fixed
- Migration capacity checks require explicit sandbox limits and account for hosted data apps and retained sandbox allocations instead of treating turn overlap as allocated capacity.
