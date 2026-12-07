# full-bleed-square-corners

**Status:** proposed

**Rule:** A panel, sheet or dialog that fills the full width of the screen or of the pane it sits in has square corners and no frame; one narrower than that keeps its rounded corners, so a surface that fills a phone screen shows no gaps at the screen edge.

**Applies to:** every surface that slides in or floats over a page: side panels, sheets, drawers, dialogs, popovers. A side panel that is narrower than the screen or its pane, on a tablet or a desktop, keeps its rounded inner corners even where its top and bottom reach the screen edge; on a phone (up to 640 px wide) every side panel fills the width, whatever its size, with square corners and no frame. A dialog keeps its rounded corners and a margin from the screen edge; a large dialog that fills a phone screen has square corners.

**Not for:** the free top edge of a bottom sheet (it faces the page, so it stays rounded), cards and controls inside a page, and author content (artifact pages, chat answers).

**Why:** On 2026-12-03 the artifact Comments and Decisions panel on a phone filled the whole screen but kept the design-system Sheet's rounded left corners, leaving two gaps at the screen edge (TEAG-3415).

**Enforcement:**

- spa: structure. `SidePanel` (`web/src/patterns/SidePanel.tsx`) marks its sheet `data-full-width` when it fills the screen or its pane, and `patterns.css` drops the rounding and the frame for that mark; no page sets corners of its own. Every `@keboola/design` `Modal` keeps a `--space-3` margin from the screen edge (`patterns.css`), so a dialog never reaches the edge with its rounded corners; a large `DialogShell` and Quick look that fill a phone screen have square corners and no border. Other surfaces: review only.
- jinja: review only. No page is a Jinja template any more (D66).

**Known gaps:**

- Popovers and menus that reach the screen edge on a phone are not measured.
- The main navigation drawer (`rail.css`) is narrower than the screen on a tablet and a phone but keeps square inner corners; it is not built on `SidePanel`.
- Nothing fails CI when a surface outside `SidePanel` and `Modal` keeps rounded corners at the screen edge.
- The `Modal` margin is set in `patterns.css` on the attributes `Modal` renders (`data-align`, `data-size`); the design system should own it, and no test notices if a release drops those attributes.
