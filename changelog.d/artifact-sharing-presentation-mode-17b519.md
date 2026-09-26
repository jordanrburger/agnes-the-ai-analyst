### Fixed
- **Artifact presentation mode no longer letterboxes full-viewport slides.**
  The presenter toolbar overlays the slide instead of reserving space at the
  bottom, so a slide sized to fill the viewport now renders full-bleed
  instead of being scaled down and pinned to the top-left corner; when a
  slide genuinely must be scaled down to fit, it is now centered instead.
  The toolbar auto-hides after 2.5s of no pointer movement or key press and
  reappears on activity or Tab focus.
- **The reader-menu button and collapsed status badge no longer sit over
  slide content while presenting.** The reader-menu "?" button now hides
  outright while presenting (it returns on exit); the status badge — the
  forced Draft/Expired/Data-held signal — stays visible but moves to a
  small badge in the top-right corner instead of being lifted above the
  toolbar.
