### Changed
- **Spaces are folders in the Artifacts grid.** The whole card is shaped like a
  folder: its name sits under the tab, its first artifacts peek out as named
  sheets, and its frosted front grows to show its details. Clicking a space
  opens the list filtered to it in place, with the space's name as the page
  title; the space's own page is still in the card menu. In the default order
  spaces are listed before other artifacts, and they use a folder icon in lists,
  pickers and the viewer's Contents panel instead of the layers icon, which
  already means saved views.
- **Grid cards stay calm and readable with any Display options.** Every card
  puts its name and who last edited it at the top, the preview in the middle,
  and states that need attention (Draft, New, live data, open comments, link
  warnings, unpublished changes) as badges on the preview. The rest of what
  Display turns on (Created, Opens and Access as icon and value, the space line,
  search matches and tags) appears on a frosted panel that slides up over the
  preview on hover or keyboard focus, and always shows on touch screens, so
  every card in a row has the same height. Opens show as "12 opens" where the
  owner counts them and are left out elsewhere. Tags are rounded pills that
  never cut a word, two per card and "+N" for the rest; your own labels carry a
  lock. Access is now off by default on cards; the list keeps its Access column.
  A new **Spaces** Display option (on by default) controls the space line.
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
