### Fixed
- **An agent can tell you how its scheduled runs went.** Asked in your own chat with it ("why did
  this morning's run not work?"), the agent now reads its own runs, their reports and transcripts
  (`agent_runs`, `agent_run_get`, `agent_run_transcript`) instead of answering that it cannot see
  them. This works only while you are typing to it in the web chat, only for that agent's own runs,
  and shows the content of runs that ran as you; scheduled, triggered and API runs still cannot
  read run history. `agent_schedule_list` also returns `last_run` for each schedule (its status,
  report and headline), so a schedule whose last tick was handed to the queue (`last_status:
  enqueued`) is no longer reported as stuck when the run finished long ago.
