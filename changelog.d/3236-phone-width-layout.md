### Fixed
- **Library no longer scrolls sideways on a phone or tablet.** A visually
  hidden label inside the table header escaped the table's scroll wrapper and
  stretched the page by up to 404 px at 375 px wide (11 px at 768 px); the
  table now scrolls inside its own wrapper.
- **Admin activity KPI cards wrap instead of running off the screen.** The four
  cards sit in a grid that drops to two rows on a narrow screen, so "P95
  latency" is no longer cut off.
- **Agent builder fits a 375 px screen.** A long agent name no longer spills out
  of its section summary, and the header action buttons (Delete, Revert to
  draft, Save) wrap inside the header instead of overrunning it.
- **Sign-in comes first on a phone.** On narrow screens the Sign In card is
  placed above the feature cards, and the build chip and Privacy link flow below
  the page instead of floating over the Sign In heading.
