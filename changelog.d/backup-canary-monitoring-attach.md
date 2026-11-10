### Fixed
- **The nightly database backup no longer fails after the OpenTelemetry Collector attaches to its restore-check
  database.** The backup now force-drops that throwaway database, so an idle monitoring connection cannot leave it
  behind for the next night's run. Running VMs pick this up when they are replaced on the new module version.
