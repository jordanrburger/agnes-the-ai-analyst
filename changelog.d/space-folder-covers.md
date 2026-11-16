### Changed
- **Spaces are folders in the Artifacts grid.** The whole card is shaped like a
  folder, with its first artifacts peeking out as named sheets and the same
  details as an artifact card on its frosted front. Clicking a space opens the
  list filtered to it in place, with the space's name as the page title; the
  space's own page is still in the card menu. In the default order spaces are
  listed before other artifacts, and they use a folder icon in lists, pickers
  and the viewer's Contents panel instead of the layers icon, which already
  means saved views.
- **Grid cards stay readable with every Display option on.** States that need
  attention (Draft, New, live data, open comments, link warnings, unpublished
  changes) sit as badges on the cover. Below the name, who last edited it and
  when stays plain text, and Created, Opens and Access shrink to icon and value
  on one line, with the full value on hover. Opens show as "12 opens" where
  the owner counts them and are left out elsewhere. Tags are rounded pills that
  never cut a word, two per card and "+N" for the rest; your own labels carry a
  lock. Each card's text sits together under its name and the cover takes up any
  extra height, so cards in a row end on one line with no gaps whichever
  options are on. Access is
  now off by default on cards; the list keeps its Access column. A new
  **Spaces** Display option (on by default) controls the space line.
- **Inside a space,** an empty space says "Nothing in <space> yet", a search
  with no results names the space, and the filter chip shows the space's name
  instead of its id while the list loads.
- **Covers without an image or summary show a document glyph** instead of grey
  bars that looked like loading.

### Fixed
- **List pages keep their bottom margin.** The last row of cards on Artifacts and
  other list pages no longer sits flush against the bottom of the page; the page
  only pulls up to the edge while a details panel is docked.
- **Quick look skips spaces,** so arrow keys step through artifacts only, and
  Alt+click on a space's name opens its details like any other artifact.
