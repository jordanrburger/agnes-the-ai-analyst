### Added
- Generate release-bound migration descriptors with the shipped runtime configuration helper, with explicit instance identity and boot holds across deployment platforms.
- Portable, release-bound native chat migration helpers with verified backups, complete workspace imports and controlled provider reconciliation through persisted admin settings.
- An optional shared host memory admission budget for native chat sandboxes, local engine sandboxes and hosted data apps, including paused containers.

### Fixed
- Restore sandbox metadata blocking before Docker starts on managed hosts, refuse runtime startup if protection fails, and deny IPv6 cloud metadata through the egress proxy.
- Validate boot holds consistently before maintenance or runtime changes, including timer and socket units, so invalid input cannot strand a transition.
- Migration capacity checks require explicit sandbox limits and account for hosted data apps and retained sandbox allocations instead of treating turn overlap as allocated capacity.
