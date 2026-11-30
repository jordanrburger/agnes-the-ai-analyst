### Added
- **An app's pages can sit in the left menu as one shared, named section.** An admin opens a
  hosted app's Settings → Left menu, names the section (for example "Financial"), and picks and
  orders the pages the app declares. Everyone who can open the app sees the section above
  Pinned; nobody else does, and it doesn't count toward anyone's pins. Inside Agnes the app is
  told the menu is shown (`agnes:menu`) so it can hide its own sidebar, and when the app moves to
  another page (`agnes:location`) the highlighted item, the `?tab=` in the address, the header
  title and the page Ask Agnes is told about follow it. While a section is shown, the title
  menu holds only actions, and pins of pages the section already covers (listed, or at the same
  path without its query) are hidden from Pinned and not offered for pinning; they come back,
  untouched, if the section is removed. New `GET /api/app-menu` and admin-only `PUT`/`DELETE /api/app-menu/{slug}`.
- **Switching pages of an app inside Agnes no longer reloads it.** An app that says so in
  `agnes:ready` (`navigate: true`) gets `agnes:navigate {tab, path}` and switches the page
  itself, so there is no blank frame; Agnes reloads the frame only if the app doesn't report the
  new page within 1.5 seconds. Back and Forward step through the pages without reloads too.
- **The left-menu section works in every sidebar state.** Expanded, its pages are text rows
  under the section name and a last "More pages…" row opens the app's other pages, so no page
  is a dead end; folding the section keeps the current page visible under its name. With the
  sidebar collapsed, the section is one icon that opens its pages (click or keyboard), marked
  current on any of them. On a phone the section flows with the menu, which opens at the
  current page. A page that only repeats a listed one (same screen, another view of it) marks
  that page instead of showing separately. `GET /api/app-menu` returns the other pages as
  `more` and the repeats as each item's `aliases`.
- **Search (⌘K) finds an app's pages** from its left-menu section, including the ones under
  More pages.
- **"Skip to Ask Agnes"** jumps from the page header straight to the Ask box under an app.

### Changed
- **Inside an app that has a left-menu section, "Apps" no longer lights up,** even on a page the
  section doesn't list.
- **The Left menu settings say who will actually see the section** (everyone, the shared groups,
  or, for a private app, only its owner, collaborators and admins), that hidden pins come back
  when the section is removed, and how many pages stay under More pages.
- **Pin to menu explains pages already in a section** and lets you unpin an older pin the
  section now hides. The header menu item for the app's settings is called "App settings".
- **The Ask bar keeps the page it's about visible as a chip once you start typing.**

### Fixed
- **A page an app declares with a query in its path (`/app/financials?lens=income`) no longer
  makes Agnes reject the app's whole `views.json`.** Fragments, backslashes and encoded `#` are
  still refused.
- **A settings form that asks before saving keeps its Save button grey until you change
  something,** like every other settings form.
- **Escape closes the menu drawer on a phone.**
- **The current-page highlight no longer lands on another sidebar row** when a scrolling list
  moves the current row out of view.
- **The Left menu settings offer Try again** when the app's pages can't be loaded.
- **An app opened inside Agnes follows Agnes's light theme even when the computer is set to dark.**
  The paper and blue themes now count as light instead of falling back to the system setting.
