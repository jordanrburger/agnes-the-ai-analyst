### Fixed
- **Access has one main heading.** On Access → Groups and Access → People the
  page title "Access" is the page's `h1` and the list's title ("Groups",
  "People") is an `h2` under it, together with the open group or person. Before,
  both titles were `h1`. Nothing changes visually.
- **The chat setup screen has a main heading.** While nothing is connected,
  "Set up Agnes for your team" is the page's `h1` (it was an `h2` with no `h1`
  above it). Nothing changes visually.
- **News keeps its title when there is nothing to show.** With no news
  published yet, or when the news fails to load, the page still shows its
  "News" title above the message, so it has a main heading like every other
  page.

### Internal
- **A list's title steps down under a page title.** `ListPanePage` tells its
  `ListPaneHeader` that the page already has its `h1` (`useListTitleTag()`), and
  `ProseView` takes a `title` that stays above its not-found and failed states.
