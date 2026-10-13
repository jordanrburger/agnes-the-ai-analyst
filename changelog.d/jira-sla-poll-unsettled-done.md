### Fixed
- **Closed Jira tickets now get their completed SLA cycle.** Tickets refetched seconds after their close kept a paused `time_to_resolution` `ongoingCycle` that Jira later reports as completed, and the SLA poll never looked at Done tickets again. The poll now also revisits Done tickets updated in the last 90 days whose stored SLA is still running, until the completed cycle is stored.
