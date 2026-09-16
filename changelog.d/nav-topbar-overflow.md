### Added
- **The topbar tucks what the old horizontal bar never carried behind a "…" menu.**
  Chats, Agents and "Take <brand> to your tools" move there, leaving the main
  row at the set people knew. The rows are the same elements the rail renders —
  nothing is duplicated — and the trigger keeps the "you are here" accent while
  they are hidden, so the current page is still visible from the bar. The column
  rail is untouched: it has the room, and it shows everything.

### Fixed
- **A live control in the top bar that did nothing.** The collapse toggle
  shrinks the column rail to a strip; in a 56px horizontal bar there was
  nothing to collapse, but it still rendered and still took a click. It is
  hidden there now, and the sweep that was supposed to catch it — it only
  walked a zone's direct children, and this sat one level in — now descends to
  every control, with a test proving it can fail at that depth.
