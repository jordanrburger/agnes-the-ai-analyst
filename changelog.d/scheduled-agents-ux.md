### Changed

- **A later success clears earlier failures.** When a scheduled run
  succeeds, that schedule's earlier failures, unanswered questions and
  flagged runs stop asking for you: they leave the rail badge, the row's dot
  and the "earlier needs you" note. They stay in the run history, marked
  "Cleared by a later run", and keep their status. This replaces the earlier
  rule that a failure a later success had covered kept asking until
  dismissed. Runs gain a `cleared_by` field (`person`, `later_success` or
  `null`).

### Added

- **Dismiss many at once.** `POST /api/v1/agent-runs/attention/acknowledge`
  dismisses every run waiting on you, or one schedule's, in one request, and
  answers with the badge's new number. A Schedules row's Dismiss now uses
  it, so it can no longer half-succeed. Web and REST only, for an
  interactive session: like the per-run Dismiss, it has no CLI or MCP
  command, so an agent cannot silence its own failure notices.
- **A "needs you" panel on the Schedules tab.** Above the table, one line
  per schedule waiting on you (never one per run): an icon for the kind of
  problem (failed, asking you something, a tool refused), what happened in
  plain words ("Failed 7 times since 08:23 today", "Asked you something 4h
  ago"), the newest run's own message, a button for the next step, and
  Dismiss. **Dismiss all** clears
  everything in one request, after one confirmation. The panel's lines, the
  row dots, the tab count and the rail badge are one number. Rows on
  `GET /api/v1/agent-schedules` gain `attention_summary`. The row menu's
  item now reads "Dismiss all runs of this schedule".
- **The rail badge leads somewhere.** `/agents`, where the badge lands, now
  says how many schedules need you with a **Review** button that opens the
  Schedules tab already filtered to them, and each agent card with a problem
  says "2 schedules need you". The cards add up to the badge.
  `/agents/schedules?show=<state>` opens the tab on any of its Show filters.
- **Edit a schedule.** Each schedule in the agent builder has **Edit**,
  which opens the form filled in; the Schedules tab's "Edit schedule" opens
  that schedule's form directly. The schedule keeps its run history. CLI:
  `agnes agent schedule edit <slug> <name> [--name] [--schedule] [--prompt]`.
- **Name a schedule the way you'd say it.** Schedule names may now be any
  text up to 64 characters ("Morning delivery check", 每日营收), not only a
  dash-separated label; every existing name stays valid.
- **New schedule from the Schedules tab.** A **+ New schedule** button in
  the toolbar lets you pick the agent it runs on (drafts marked), which opens
  that agent's add form, or **Build a new agent** first. The default agent is now called by the instance's name
  on this page, as it is everywhere else, not "Default".
- **Run now.** Test a schedule without waiting for its next time: **Run
  now** on the Schedules tab's row menu and on each schedule in the agent
  builder. The row shows Running, then the result. It never moves the next
  scheduled run, works on a paused schedule and a draft agent, and a failure
  of a run you started yourself doesn't count towards what needs you, since
  you're watching it. `POST /api/v1/agents/{slug}/schedules/{id}/runs`; CLI:
  `agnes agent schedule run <slug> <name>`. It isn't offered on a deployment
  that keeps no run history.
- **Cadences in words, in your time.** The Schedules tab, the agent builder
  and `agnes agent schedule list` say "Weekdays at 06:00 UTC" instead of
  `cron 0 6 * * 1-5` ("Every 3 months on the 1st at 09:00 UTC" too), and the
  pages add your own time beside it ("· 08:00
  your time", with "next day" when it crosses midnight). The expression stays
  as the tooltip. The builder's form picks the cadence from **Every few
  hours / Every day at / Weekdays at / Every week on**, with **Custom…** for
  anything else. Schedule rows gain `schedule_label`.
- **The builder tells the same story as the Schedules tab.** Each schedule
  in the agent builder shows how its last run went (Failed, Needs input,
  Succeeded), how many runs need you, and a **History →** link that opens
  that schedule's runs on the Schedules tab; it used to say only that a job
  was queued. The builder's Runs list gains **Dismiss** for runs that need
  you, and marks "needs you" only on runs the badge counts: a chat turn or a
  Run now you watched is no longer marked. Runs gain `asks_owner`; per-agent
  schedule rows gain `last_run`, `attention_count` and `run_count`.
- **Every failure says what fixes it.** Each line of the Needs-you panel,
  and each failed run in a schedule's history, has one next step: a link to
  the part of the agent that changes the cause (a run budget, a tool that
  needed approval), **Try again** when the cause is usually temporary (the
  model was busy, a restart; on the panel the button shows the run starting
  and the line leaves when it succeeds), or "Needs an admin" when only an
  admin can fix it (the instance's daily AI budget; an admin gets **Raise the
  daily budget** instead). A question the agent asked offers two answers:
  **Answer in chat** for that run, and **Edit the prompt** for the runs
  after it, which opens the schedule's prompt with the question shown above
  it. Newest problems come first, and a paused schedule or a draft agent is
  marked as such. **Allow the tool it needed** opens the agent's approvals
  list on the tool the run was refused (runs record it: `agent_runs.
  attention_tool`, migration `0179`), or says when that tool is not in the
  list. A conversation a schedule started invites a reply ("Reply to
  Pipeline Watch…") rather than the new-chat prompt. Anything else opens its conversation or
  the agent. Runs gain `fix`.
- **A notification when a schedule starts needing you.** The first time a
  schedule's unattended run fails, asks a question or has a tool call
  refused, its owner gets one notification in the desktop app ("Hourly
  freshness failed", with the reason and a link to the Schedules tab). A
  schedule that keeps failing doesn't notify again until its runs are
  dismissed or a run succeeds, and a run you started yourself never
  notifies. The web app does not show these yet; email and Slack delivery
  are separate work.

### Fixed

- A run that failed because an approval decision could not reach the agent
  (`engine_approval_failed`) now offers **Try again**; it used to send you to
  the approvals list, which could not fix it.

- Changing a schedule's cadence no longer fires an unrequested run: the new
  cadence counts from the edit, the way a new schedule's does. Before, an
  edit such as "every 1h" to "daily 07:00" made at 08:00 read the 07:00 slot
  as missed and ran at once.

- The Schedules table no longer runs off the right edge at common desktop
  widths with the sidebar open: "N earlier need you" moved under the Last
  run badge, so the column that says whether anything broke stays in view.
