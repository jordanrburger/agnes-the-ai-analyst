### Changed
- **Artifact readers now see when live data can be refreshed again.** Inside
  the author's refresh interval, *Refresh data* in the document menu stays
  visible but disabled (`aria-disabled`) and says, in the reader's local
  time, when the next refresh is available, instead of disappearing and
  printing a raw UTC timestamp. The live-data helper re-reads the data
  manifest once that time passes and fires `onData`, so a refresh control
  rendered by the document's own script re-enables without a page reload,
  and the live-data authoring recipe now shows the next-refresh time next to
  its Refresh button.
  A reader who can never refresh (an anonymous reader of a public
  snapshot, a view-as session on shared data) now gets `next_allowed_at:
  null` in the data manifest, so no page promises them a refresh time.
