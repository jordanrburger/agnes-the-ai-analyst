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
- **The badge counts only what the Activity page can show.** A chat turn that
  failed in front of you, and a run of a schedule you have since deleted, both
  used to light it — and both sent you to a page with no row to click. Now it
  counts a schedule's runs while that schedule exists; deleting a schedule
  stops its old failures asking.

- **A schedule warns before it fails on an expired sign-in.** A scheduled run
  runs as you, so when your connection to a per-user source has lapsed —
  an expired OAuth grant, a removed token — every schedule of an agent that
  reaches it is about to fail or answer without that data, with nobody
  watching. `/agents/schedules` now says so up front, in two places that
  each say something the other cannot: one notice at the top — the same
  panel the Agents tab uses — naming every lapsed connection with how many
  schedules it blocks, with **Reconnect**, and "Connection to X expired" (or
  "2 connections expired") under the next run of every affected schedule. A
  `Connection expired` filter finds them.
- **Red on the Schedules page means a run failed, and nothing else.** The
  unseen-run dot and "· 1 earlier needs you" read as unread markers, a failed
  run's error sentence reads in body text beside its Failed badge, and a
  lapsed connection is a warning under Next run with its Reconnect on the
  card alone — only a connection never set up, which the card does not list,
  keeps a Connect link on its row. Before, one expired sign-in repeated in
  red on every row it touched made a mostly healthy page look broken.
- **A next run already in the past reads "Overdue"**, in warning ink, rather
  than "Next run: 2d ago"; hovering says when it was due and that the
  scheduler is probably not running. Within five minutes of its time it reads
  "Due now". A run with no conversation no longer carries a grey
  "No transcript" label on every line of its history.
- The summary sentence above the table is gone: the toolbar's Show filter
  carries the same counts against each option, and the badge already says
  how many schedules need you.
- **The badge counts schedules, not runs.** One schedule failing nightly
  against one dead token is one problem, however many mornings it has been
  true; the count climbed to "9+" for it. The rail, the tab and the page's
  opening sentence now say "2 schedules need you", and dismissing a row
  clears every run it holds.

### Internal

- `GET /api/v1/agent-schedules` rows carry `attention_count` /
  `attention_run_ids` / `connection_issues` and the envelope carries
  `attention_total` (schedules, not runs) and `lapsed_connections`;
  `agnes agent schedule list` prints `needs_you`. The per-user connection
  status assembly `/me/connections` renders moved to
  `app/services/per_user_connections.py` so both pages read one truth.

- `ds.tabs` items accept an optional `count` (with `count_label` for screen
  readers), and the shared row menu accepts `actions` as a function so a
  caller's actions can follow live row state — the same reason it already reads
  `session` at open time rather than at build time.
- The count on the Schedules tab is taken from the same read as the table
  under it, and a schedule whose agent has been deleted no longer counts
  anywhere — so the badge can never say "2" over a page with nothing to show.

