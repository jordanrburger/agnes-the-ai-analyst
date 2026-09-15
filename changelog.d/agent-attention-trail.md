### Changed

- The attention count now appears **on the Activity tab**, not as a banner on
  the agent builder. A bare "1" beside the word Agents in the rail is a number
  with no referent, and the banner that tried to explain it in a sentence
  hijacked the builder page, pushed the whole page down each time it appeared
  or cleared, and still left the reader to find the row it was about. The count
  sits against the word it counts, one step from the rows it points at: rail →
  tab → row.
- A schedule whose last run failed and hasn't been seen is marked in the table
  and sorts first, so the count lands on something. The mark clears on Dismiss
  while the run stays failed — acknowledging is about the reader, not about
  rewriting what happened — and the tab's count follows it down.
- **Dismiss** is on the row's own menu rather than only inside its opened run
  history, which on an instance without run history could not be opened at all.

### Internal

- `ds.tabs` items accept an optional `count` (with `count_label` for screen
  readers), and the shared row menu accepts `actions` as a function so a
  caller's actions can follow live row state — the same reason it already reads
  `session` at open time rather than at build time.
