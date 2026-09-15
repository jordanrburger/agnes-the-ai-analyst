### Added

- A failed agent run now finds you: the rail's **Agents** row carries a count of
  runs waiting on you, and while any are, that row leads to Activity rather than
  the builder — the badge is the reason you are clicking, and the builder cannot
  explain it. Dismissing a run from its history clears it without pretending the
  run succeeded.

### Internal

- The count reads the same predicate `GET /api/v1/agent-runs/attention` serves,
  so the rail's number and the page it leads to cannot disagree. It answers 0
  for every reason it might be unanswerable — agent profiles off, `agent_runs`
  unavailable, the read failing — because a badge that might be wrong trains
  people to ignore the one that is right.
