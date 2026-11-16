### Changed
- **Spaces look like folders in the Artifacts grid.** A space's card shows a
  folder holding its first artifacts, with the space's summary on the folder's
  front, the way an artifact's cover shows its own summary. Clicking a space
  opens the list filtered to it in place, with the space's name as the page
  title; the space's own page is still in the card menu. In the default order
  spaces are listed before other artifacts, and they use a folder icon in lists,
  pickers and the viewer's Contents panel instead of the layers icon, which
  already means saved views.
- **Every grid card says the same three things in the same places:** the name,
  who last edited it and when (with Draft on the right, never cut off), and how
  it relates to spaces (the space an artifact sits in, or how many artifacts a
  space holds). A new **Spaces** Display option (on by default) controls the
  space line. Private artifacts say "Only you".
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
