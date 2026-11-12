### Added
- **A workflow can run a set time after its previous run finished.** `trigger:
  {schedule: "after 5m"}` starts the next run 5 minutes after the previous live
  run ended, also a failed one or one started by hand (at least 1 minute; the
  `every` and `cron` schedules keep their 15-minute minimum). Such a workflow
  needs a time limit in `budget.minutes`. See
  [Workflows](/documentation/workflows).

### Changed
- **A workflow with a schedule runs one live run at a time.** Starting a run by
  hand while another live run of it is open is refused with `409
  run_already_open`, and a scheduled run waits until the open run ends. Test
  runs and replays are not held back. Before, only scheduled runs waited for
  each other.
