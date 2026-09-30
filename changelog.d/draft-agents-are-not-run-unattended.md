### Fixed

- A schedule belonging to a **draft** agent no longer fires. `status` is a toggle both ways, so an agent that was Ready and carried schedules could be switched back to Draft and Agnes would keep running it unattended on its cadence — a configuration its owner had said wasn't finished. The sweep now skips it without consuming the tick, so the schedule resumes on its own the moment the agent is marked Ready.

### Changed

- `/agents/schedules` says why a schedule isn't going to run instead of showing a next run it will never reach: a draft agent's rows read **"Agent is a draft"**, are counted separately from paused ones in the page's opening line, and name the fix. `GET /api/v1/agent-schedules` carries the same fact as `agent_is_draft` (also in `agnes agent schedule list` and the `agent_schedules` MCP tool).
- A schedule that nobody has acknowledged a failure on now sorts above the dormant rows and keeps full contrast, rather than sinking under healthy schedules — it is what the rail badge counts, and getting paused *because* it broke is the likeliest order of events.
- The agent builder's Schedules section says a draft's schedules don't run yet. They are still authorable there: cadence is part of designing an agent, and making someone mark it Ready first just to come back and add one would break the builder's single pass through the sections.
- A draft agent's card no longer offers **Chat**: the composer's agent picker withholds drafts and the scheduler refuses to run them, so the button led to a conversation the picker beside it denied existed. It offers **Edit**, opening the builder where the unfinished work is; Preview is a tab inside it.
