### Fixed
- **Corporate memory's Duplicate Candidates queue no longer fills with pairs
  nobody needs to review.** The queue, its badge, and the "has duplicate"
  filter now show only pairs whose two items are both still pending or
  approved. A pair touching a rejected, revoked or expired item drops out of
  view; nothing is deleted.
- **A new memory item is flagged as a likely duplicate only when its text
  resembles the other item's,** not merely because they share two entity
  tags. Each new item is paired with at most its three closest matches among
  the 100 most recently updated items in its domain.
- **Reworded copies of a fact already in memory are merged instead of stored
  again.** The paraphrase check now searches the domain the item is actually
  stored in (engagement facts land in the engagement domain, not the topic
  the model reported). It also scores texts of 200 or more characters
  correctly; before, difflib's automatic junk heuristic marked their common
  characters as noise, so real paraphrases scored too low to match. A
  near-identical fact that changes a number, date, weekday, month or negation
  is never merged; it is stored and reaches the contradiction check.
- **A long conversation can no longer mint the same facts over and over.**
  When the transcript detector runs out of its time budget, it stores the
  remaining facts without the slow duplicate and contradiction checks,
  finishes the session and records the overrun, including how many facts it
  stored that way. Previously
  it gave up and retried every 15 minutes, re-extracting the transcript each
  time, and the reworded copies landed as new items.
