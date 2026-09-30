### Fixed

- The Activity table lost every row action — Pause, Resume, Open agent — on any
  instance that cannot record run outcomes. The menu was wired behind the same
  guard as the expand control, so "this row cannot expand" silently meant "this
  row has no actions", on exactly the instances where pausing a failing
  schedule is the only thing you can do.
- That table's row menu rendered as a 4px sliver with a zero-width icon in
  unthemed black. The shared component deliberately leaves its trigger to each
  host to size; this page provided nothing.
- "Run outcomes are not available on this instance" showed its title and hid
  its explanation, so it warned without saying why or that the schedules still
  run.
- The Activity table was cut mid-column at narrow widths with no cue that it
  scrolled. It now uses the same wrapper as ten admin tables, which carries the
  edge cue too.
- Row heights wobbled by a few pixels depending on whether a row had a status,
  and again when a status wrapped to two lines at a narrow window.
- A schedule's queue state read "Queued: enqueued" or "failed_enqueue" —
  the database's vocabulary, verbatim. It now says Queued / Still queued /
  Could not queue, and still says in its tooltip that queuing is not an
  outcome.

### Changed

- A conversation from before agents existed reads as the default agent's again,
  rather than "Not recorded". Back then there was one chat and it was that one,
  so the stricter reading was true about the column and false about the world —
  it cost every such conversation its mark and grew a "Not recorded" bucket in
  the agent filter. A conversation whose agent was DELETED still says so; that
  was the case actually worth fixing.
- A /skills Preview's throwaway session no longer appears in the conversation
  list. Its agent is deliberately invisible everywhere else, and the session was
  the one place that machinery reached the person's own history — where it read
  as an ordinary chat with a blank where its agent belongs.
- An agent card on `/agents` wears the agent's own mark instead of a generic
  glyph shared by every card, and the default agent is called by the instance's
  name there as it already was in chat. One agent, one appearance, one name.
