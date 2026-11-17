### Changed
- **The Artifacts grid shows tiles with a caption underneath.** Each artifact is
  a preview tile and each space is a folder-shaped tile with its first artifacts
  peeking out as named sheets and its count on the front. The name and details
  sit under the tile, outside it, so every tile is the same shape whatever
  Display shows. States that need attention (Draft, New, live data, open
  comments, link warnings, unpublished changes) sit as badges on the tile; the
  checkbox, Quick look and Watch appear in the tile's corners on hover and ⋯ next
  to the name. Under the name: who last edited it and when, then where it lives
  and its first tag, then Created, Opens and Access as icon and value. Opens
  show as "12 opens" where the owner counts them and are left out elsewhere.
  Access is now off by default on cards; the list keeps its Access column. A new
  **Spaces** Display option (on by default) controls the space line. Clicking a
  space opens the list filtered to it in place, with the space's name as the
  page title; the space's own page is still in the menu. In the default order
  spaces are listed first, and they use a folder icon in lists, pickers and the
  viewer's Contents panel instead of the layers icon, which already means saved
  views.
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
