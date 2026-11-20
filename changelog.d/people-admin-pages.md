### Changed
- **One People page.** People is one page with three views, Reporting lines, People
  and Units, switched by the tabs under the title. The list opens first and the
  last view you used is remembered in this browser. Switching keeps your search
  and the person you were looking at, `/people/list`, `/people/units`,
  `/people?focus=` and the other old addresses land in the right view, and the
  agents switch no longer appears twice on the chart.
- **Admin → Directory is split into Sources, Review and Sync.** Sources are
  ordered with up and down arrows, with history, Revert and the stale badge.
  Review holds the correction reports and the admin edits that differ from the
  sources, each with **Release**, the people directory sync could not tie to one
  account, each with **Link**, **Unlink** and **Aliases**, and the people an
  identity provider reports as having left, with the day they drop out of the
  chart. Sync shows each provider's schedule, last sweep, change cursor, people
  leaving and last error in the provider's own words, and says where to turn
  sync on while it is off. The Inbox items for correction reports and agents
  without an owner open Review.
- **One "Did it help?" item in the Inbox.** A Help Record and a noticed piece of
  work both ask "Did ‹name› help you?" with **Yes**, **Not really** and **Hide**.

### Added
- **A manager confirms a correction report.** A report about someone with a
  manager in the directory is offered to the manager first, in their Inbox; the
  admins then see "Confirmed by ‹manager›". `POST
  /api/directory/corrections/{id}/confirm`, `agnes directory correction-confirm`,
  MCP `directory_correction_confirm`. The correction dialog now says where each
  field comes from, for example "Title comes from the hr import, imported 2 days
  ago".
- **Directory Review asks before releasing an admin edit and follows the People switch.** **Release** names the person, the field and the value the sources give back before it removes the edit, Differs from source reads every page of differences, and with People off Review hides the person lookup, Unmatched and Left. A manager linked to an Agnes account under another email can confirm a report about their team, and the confirmation never returns the reporter's note. **Hide** on a help prompt in the Inbox removes it with an Undo, and a long team, reports or peers collection in the focus view has a quick filter.
