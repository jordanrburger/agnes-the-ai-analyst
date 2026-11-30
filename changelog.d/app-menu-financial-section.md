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

### Changed
- **"Show conversation" is a button in the Ask bar under an app** instead of a pill floating
  over the bottom of the app.
- **Inside an app that has a left-menu section, "Apps" no longer lights up,** even on a page the
  section doesn't list.

### Fixed
- **A page an app declares with a query in its path (`/app/financials?lens=income`) no longer
  makes Agnes reject the app's whole `views.json`.** Fragments, backslashes and encoded `#` are
  still refused.
- **A settings form that asks before saving keeps its Save button grey until you change
  something,** like every other settings form.
- **Escape closes the menu drawer on a phone.**
- **An app opened inside Agnes follows Agnes's light theme even when the computer is set to dark.**
  The paper and blue themes now count as light instead of falling back to the system setting.
