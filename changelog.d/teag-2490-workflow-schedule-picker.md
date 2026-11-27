### Added
- **Pick a workflow's schedule instead of typing it.** In the diagram editor
  the Starts card now holds only how a run starts. A schedule is chosen like an
  agent's: every day, weekdays, chosen days or monthly at a time, every few
  hours, a number of minutes after the previous run, or Custom for any other
  schedule. The panel says the schedule in words and lists its next three runs
  in your own time. An existing schedule opens in the picker when it can and as
  Custom when it cannot.
- **Workflow schedules have a time zone.** `trigger: {schedule: "cron 0 7 * * 1-5",
  timezone: Europe/Prague}` runs at 07:00 Prague time all year, across
  daylight-saving changes. Without `timezone` a schedule means UTC, as before,
  so existing workflows keep their meaning and their digest. The edit preview
  (`agnes workflow edit-preview`, MCP `workflow_edit_preview`) returns the next
  runs.

### Changed
- **A workflow's limits and bindings moved out of the Starts card.** A line
  above the diagram sums up the run limits ("Budget $2.00 · 50K tokens · 30 min
  · Pauses after 3 failed runs"), and **Workflow settings** opens the goal, the
  description, the limits and the bindings, now listed as **Used values** with
  how many steps use each. A problem in one of them is listed above the diagram
  with **Open settings**. The agent builder and the workflow editor share one
  schedule picker (`CadenceEditor`).
