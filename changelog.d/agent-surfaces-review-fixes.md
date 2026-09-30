### Fixed

- **`/agents/schedules` returned a 500 on Postgres as soon as any schedule had
  run once.** The page and the API consumed the same rows but only the API
  serialised them, so the page sliced a `datetime` like a string. Every test
  missed it: they run on the backend where run history does not exist, so that
  value was always null. The service now produces one wire-ready shape for both.
- A conversation opened from `agnes chat <slug>` was labelled **Automated** and
  dropped out of the sidebar. Whether nobody started a conversation is now read
  from the run's own trigger, not from its transport — a CLI session arrives on
  the same surface a schedule does, so the transport could never answer it.
- The conversation list ran one database query **per conversation** to filter
  Preview sessions, on a list with no limit that every page in the app fetches.
  It is one read for the whole list now.
- An agent Agnes could not read was labelled as the default agent — a confident
  claim about who answered, assembled out of a failed query. It says the agent
  is unavailable instead.
- A schedule on the default agent showed a monogram reading `DE`, and one named
  only with an emoji showed an empty coloured tile. The Activity table resolves
  the mark the same way every other surface does.
- `agent_runs` gained the two indexes the activity reads need (migration 0165);
  both were sequential scans over the one table here that grows without bound.

### Changed

- The summary line above the table only counts schedules that have actually
  run. It said "the rest are on track" of schedules that had never run, were
  still queued, were mid-run, or were paused — none of them known to be on
  track, on the one line designed to be read instead of the table.
- Rows lead with what needs attention: failures first, then soonest-to-run,
  with paused schedules last. They were in creation order, which answers
  nothing and put the only failure below the fold.
- "We can't show how these runs went" replaces copy that explained the
  deployment's database to the reader.
- "Open agent" is "Edit schedule" and lands on the agent rather than the card
  grid.
- A run costing less than a cent shows `<$0.01` rather than rounding up to
  `$0.01`, which made ten cheap runs look like ten times their cost.
- A long agent name on `/chats` ellipsises again instead of hard-clipping.
