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
  space opens it in the viewer, with its artifacts in the Contents tree on the
  left, so you move between them without leaving the space. In the default order
  spaces are listed first, and they use a folder icon in lists, pickers and the
  viewer's Contents panel instead of the layers icon, which already means saved
  views.
- **Inside a space,** an empty space says "Nothing in <space> yet", a search
  with no results names the space, and the filter chip shows the space's name
  instead of its id while the list loads.
- **Covers without an image show a designed miniature of the artifact.** Its
  title sits on a small window or slide on a field in its kind's colour, then a
  layout that fits the kind: a page gets a hero, a pull quote or a figure, a
  report gets tiles and a chart, a sheet a table, an app a dashboard, a deck a
  slide with a strip of thumbnails. The layout and colour field are picked from
  the artifact, so neighbours differ and a reload keeps them.
- **The Artifacts page is calmer and no longer jumps while it loads.** Title,
  count, ⓘ, search, ⋯ and New share one header row; the sentence under the
  title is gone except for a saved view's own description. My watches, Systems
  and Trash moved into ⋯. The places are now named All, Mine, Shared with me and
  Recent. The toolbar holds the places and views, then "N unpublished", Filter
  and Display, and it sticks to the top of the page while you scroll, with a
  hairline once it is stuck. "N unpublished" replaces the Unpublished changes
  banner that arrived after the list and pushed it down; it opens the same list
  in a popover. In the default order spaces get their own **Spaces** section
  above an **Artifacts** section.
- **The list layout is tidier.** The Status column is gone; Draft and other
  states sit next to the name, as they do on grid tiles. Quick look, Watch and
  ⋯ keep the same size and line up on every row, spaces included.

### Fixed
- **List pages keep their bottom margin.** The last row of cards on Artifacts and
  other list pages no longer sits flush against the bottom of the page; the page
  only pulls up to the edge while a details panel is docked.
- **Quick look skips spaces,** so arrow keys step through artifacts only, and
  Alt+click on a space's name opens its details like any other artifact.
