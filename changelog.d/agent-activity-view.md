### Added

- **Schedules**, a second tab on `/agents`: every schedule you own across every
  agent, with when it next runs, how its last run went, and — on opening a row
  — that schedule's recent runs with what each produced. Until now a scheduled
  agent disappeared the moment you created it: the only record of a run was a
  dispatch status that said whether Agnes queued a job, and the outcome sat
  unjoined across three tables.
- Pausing and resuming a schedule from that table, and a link into the run's
  own transcript.
- The table carries the same search · Filter · sort toolbar as `/chats` and
  `/library`: search over a schedule's name, agent and prompt; a Show filter
  on the row's state (Needs you, Failed last time, Running, Succeeded, Paused,
  Held by a draft agent, Hasn't run yet) and an Agent filter once there are
  two agents to tell apart; four sort orders, with schedules that need you
  pinned on top through all of them.
- An opened row leads with the schedule's prompt — what the agent is actually
  asked to do, which the name alone does not say — and the agent's name on the
  row is a link to its builder, open at its schedules.
- An agent's card counts its schedules in its footprint line ("· 3 schedules")
  beside the surfaces it answers on, so an agent that runs itself is
  distinguishable from one that only answers when asked.

### Changed

- The shared conversation row menu accepts a caller's own action list, so a row
  that is not a conversation gets the same popover, focus handling and
  outside-click rather than a second menu that drifts from it.

### Internal

- `app/services/agent_activity.py` is the one assembly behind both the page and
  `GET /api/v1/agent-schedules`.
- A failed run shows its error on the row and says **No transcript** instead of
  offering a link that goes nowhere — a run that fails never gets far enough to
  write a conversation, which is also why the chat list could never have been
  the home for this.
- The two tabs share one header, so the tab strip and any page notice sit at
  the same height whether you are on Agents or Schedules — switching no longer
  moves the page.
- Before the first schedule exists, the tab explains what a schedule is and
  opens the door to making one: with no agent yet, Create an agent; with one
  agent, a button straight into that agent's Schedules section; with several,
  one chip per agent leading to the same place, drafts marked as such.
- The shared empty/failed state panel draws its action as a button on every
  page — it used to depend on a stylesheet only a few pages load, so on the
  others the action rendered as a bare underlined link.
- The Show filter's counts mean what the rows show: "Connection expired" is
  the schedules about to run into one (the rows warning under Next run), and
  "Hasn't run yet" excludes a schedule that was queued but has no recorded
  outcome. Dismissing a run takes its row out of "Needs you" at once, and
  pausing or resuming a schedule keeps the search, filter and sort you were in.
- A Dismiss from the row menu that did not go through now says so on the row,
  and the count over a schedule's older asking runs follows each Dismiss.
- The expired-connection card is shown only when a schedule about to run
  reaches the connection; one only a paused schedule or a draft's uses is not
  a warning yet.
- The builder's schedule list uses the same words for a run's queue status as
  the Schedules tab (Queued, Still queued, Could not queue).
- An opened schedule reads as one group with its runs: the row's divider goes
  while it is open, and the runs sit in a labeled grid (Outcome, When, Took,
  Cost, What happened) so they scan down a column like the table above. The
  prompt is one line with More to unfold it, and a schedule with many runs
  continues a page at a time under "Show older runs".

