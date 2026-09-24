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

### Fixed

- **Dismiss now moves the sidebar badge too.** Dismissing a run updated the
  Activity tab's count and left the rail's number where it was until the next
  page load — a number pointing at nothing, on the one control whose job is
  to make it go away. The rail badge, the tab count and the page's opening
  sentence are now one number restated three times, and every Dismiss moves
  all three.
- **A failure a later success has covered is findable.** The badge counts
  every run still asking for you; the page marked only each schedule's newest
  run. So a schedule that failed on Monday and succeeded on Tuesday read
  `Succeeded` with nothing to click while the badge kept saying `1`. Such a
  row now carries the mark, sorts first, says `· 1 earlier needs you` beside
  its `Succeeded`, and its opened history lists the older failure under its
  own heading even when it has scrolled off the recent runs.
- **A failed run with no schedule row gets its own list.** A webhook or
  delegation that failed — or a run of a schedule since deleted — counted in
  the badge and appeared nowhere. `/agents/activity` now lists these above the
  table, each with a Dismiss.
- **A chat turn that fails in front of you no longer lights the badge.** The
  badge counts runs nobody was watching (`schedule`, `webhook`, `delegation`);
  a `chat`, `manual` or `api` failure happened in front of whoever asked, and
  counting it sent people to a page with no row for it.

### Internal

- `GET /api/v1/agent-schedules` rows carry `attention_count` /
  `attention_run_ids`, and the envelope carries `attention_total` and
  `unscheduled_attention`; `agnes agent schedule list` prints `needs_you`.

- `ds.tabs` items accept an optional `count` (with `count_label` for screen
  readers), and the shared row menu accepts `actions` as a function so a
  caller's actions can follow live row state — the same reason it already reads
  `session` at open time rather than at build time.
