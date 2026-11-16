### Fixed
- **Access has one main heading.** On Access → Groups and Access → People the
  page title "Access" is the page's `h1` and the list's title ("Groups",
  "People") is an `h2` under it, together with the open group or person. Before,
  both titles were `h1`. Nothing changes visually.
- **The chat start screen has exactly one main heading.** While nothing is
  connected, "Set up Agnes for your team" is the page's `h1` (it was an `h2`
  with no `h1` above it). In a conversation that has no messages yet, the
  conversation's name in its header stays the only `h1` and the agent name and
  setup title below it are `h2` (before, the agent name was a second `h1`).
  Nothing changes visually.
- **News keeps its title when there is nothing to show.** With no news
  published yet, or when the news fails to load, the page still shows its
  "News" title above the message, so it has a main heading like every other
  page.

### Internal
- **Titles step down under a page title already shown.** `PageTitledContext`
  (set by `ListPanePage` and by the chat landing under a thread header) moves
  `ListPaneHeader`, `RecordTitle` and `SectionTitle` down one level, and
  `ProseView` takes a `title` that stays above its not-found and failed states.
