### Changed
- **The artifact review page opens on the comments that are still open.**
  Comments already addressed in a version, and dismissed ones, are hidden
  together with their highlights in the document; the count reads "3 of 12
  threads" while any are hidden, and the status filter or Clear filters brings
  them back. A link to one comment still shows it whatever its status. The
  chosen status is remembered in the browser.
- **The review page's status filter moved into a menu.** A single Filter and
  sort threads button, marked with a dot while it hides something, replaces
  the row of controls above the thread list; the People filter keeps its own
  button.

### Added
- **Sort artifact review comments oldest first.** The filter menu on the
  review page gains a Newest first / Oldest first choice, remembered in the
  browser; under Oldest first a comment you just posted is scrolled into view.

### Fixed
- **The People filter on the artifact review page closes when you click into
  a comment field.** Those fields stop click propagation, so the popover used
  to stay open over the thread list.
