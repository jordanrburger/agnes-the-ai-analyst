### Added
- **A second opt-in Artifacts list at `/artifacts-filters`, to compare with
  `/artifacts-preview`.** Tabs of views (All I can see, My work, Sent to me,
  Watching, All on instance for admins, then Design systems and Trash) sit
  above one list of artifacts. Above the list: a search box that filters as
  you type, the Library's Filter menu (press F) for tags, status, live data,
  owner, agent, topic, access, last edited and open comments, with several
  values per filter and a count on each, and a Display menu whose Ordering
  sets the order (a dot on Display and a note above the list say when it is
  not the default). Design systems opens inside the page, with
  a side panel to create one and, for admins, the starter set. Like the
  Library, it sits on a white page. Selecting a row shows its details beside
  the list: a compact action bar (open, watch, copy link or trash under ⋯,
  and an expand button to its full page); a list of properties (status as a draft or final switch,
  owner, agent, live data, created, and your tags as chips with a searchable
  list that checks the tags already on it and creates a new one only when you
  choose to); access in place for the owner
  or an admin (people and groups as Reader, Commenter or Editor, with hints
  that follow the comment rules, each change confirmed with Undo, and who can
  open it: only them, everyone signed in, or anyone with the link after a
  confirmation, with an optional password), or for anyone else how they got
  access; the latest open comments with their quoted passage, plus who can
  comment (locked while it is final) and whether everyone sees all comments; counting readers and Ask
  Agnes; and recent versions. The full settings page stays one link away and returns
  to the same list. Selecting a row keeps your place in the list. An eye on each row watches an artifact, your own
  included, and ticking rows lets you mark them final or draft, tag, watch or
  trash them together, or restore them from the trash; actions that cannot
  apply to what is ticked are hidden or greyed out. Each filter becomes a chip you can edit or remove,
  and an empty result names the filter to remove. Rows lead with a status dot, show the
  agent that made them, mark live data, open comments and new shares, and their
  menu marks final or draft and moves to or from the trash. Sent to me
  shows only what was sent to you or your groups. The whole view lives in the
  URL. It follows the same `features.artifacts_list_preview` switch and
  collects its own visits and votes under the preview key `artifacts-filters`.

- **Display, tag filters and a way to the full page on `/artifacts-filters`.**
  The Display menu also groups the list by status, owner, agent, tag,
  access or last edited (groups fold away and show a count) and picks what each
  artifact shows, remembered per browser. Tags are now a filter in the Filter
  menu too: tick several to see artifacts that carry all of them, or switch to
  any of them; old `?tag=` links still work. The details panel's expand button opens the artifact's details page,
  where its settings are too.

- **Saved views on `/artifacts-filters`.** Filters, sort and display choices can be saved as a named view
  with a description, which becomes a tab of its own; a changed view offers
  Reset, Save as new view and Save view in the filter bar, and creating or
  editing a view turns that bar into the view itself: its name and
  description, a note on what it starts from and keeps, and below them the
  filters it keeps as chips with a "+" to add one and Display as an icon.
  While it is open the search and toolbar step aside. A small pencil on the open view's
  tab, shown on hover, edits or deletes it, with Undo after a delete. Changes
  to a view survive switching tabs and mark the tab with a dot, each built-in
  tab keeps its own display choices, the tab strip measures what fits and pins
  its menu and utilities, and on a phone one menu holds every view. The
  Keyword filter is now called Topic and, like Tags, can match any or all.
  Saved views stay in the browser for this preview.

- **Filter options on `/artifacts-filters` read the same every time.** Status,
  Data, Access, Edited and Comments always list all their values, a value no
  artifact has right now muted with a 0 but still selectable (so a saved view
  can wait for it); Tags, Owner, Agent and Topic list the values in use.
  Edited takes one range at a time (today, last 7 days, last 30 days, older
  than 30 days), and older links that ticked several keep the widest. The
  New button on the artifact tabs is now New artifact; design systems are
  created from their own tab.

- **A calmer details panel on `/artifacts-filters`.** The title leads, with
  the summary under it and a pencil to rename that shows on hover (always on
  touch). Properties are single quiet lines: Status opens a small Draft or
  Final menu, and Access reads like "Only you" or "Anyone with the link". The
  actions are icons beside a Share button. Sharing and who can comment move
  into a Share dialog, opened from Share, from Access or from a row's Share…,
  which repeats each change with its Undo so the keyboard can reach it.
  Comments and versions sit together under Activity. Counting readers, Ask
  Agnes and comment visibility live on the full settings page, which the panel
  links to.

- **A grid layout with previews on `/artifacts-filters`.** Display gains
  Layout: List or Grid. In the grid each artifact is a card that opens with a
  read-only preview of its current version, loaded only as cards come near
  the screen. It uses the same one-time embed as the version compare view, so
  live data and the reader menu stay off. A checkbox in the corner of each
  preview ticks cards for the same bulk actions as the list. The layout is
  kept per tab and in saved views.

- **Content systems on `/artifacts-filters`.** A Content systems tab next to
  Design systems lists the document types and writing styles you can use,
  built in and from the Store, with a search and a link to each guide on the
  existing content systems pages.

### Changed
- The banner on `/artifacts` now offers both new pages as "Design A"
  (`/artifacts-preview`) and "Design B" (`/artifacts-filters`), each carrying
  the current search and filters.
  It is a new banner, so people who dismissed the earlier one see it once more.

### Internal
- The guard that checks every `tw:` class against the design-system stylesheet
  now also checks important classes such as `tw:!bg-transparent`, which it
  used to let through unchecked.
- A React page can opt into the white page surface the index pages use
  (`"sheet": true` in `web/spa-routes.json`) and into a full-width container
  for a page with its own sidebar (`"full_width": true`), and the filter toolbar pattern
  gained the Library's on/off switch (`FacetToggle`) and its tab row
  (`FilterTabs`).
- The shared React filter menu (`FacetFilter`) can show how many rows each
  value would leave under the other filters (hiding values that would leave
  none) and keep a fixed value order, both opt-in. Opening it moves focus into
  the menu, and closing it with Escape returns focus to the Filter button.
  Its categories also open on mouse hover, like the Library's, and the arrow
  keys move through categories and values. `IndexBody` can mark a selected row.
- The artifact settings page accepts a `return` link back to the Design B list
  (only that page's own addresses), so its Artifacts link returns to the same
  view.
