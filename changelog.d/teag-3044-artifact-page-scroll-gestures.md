### Fixed
- **Scrolling an artifact on a phone answers the first swipe.** When the whole
  page scrolls, the artifact's frame no longer keeps a few pixels of its own
  scroll, so a swipe at the very top or bottom moves the page instead of doing
  nothing. The page also becomes scrollable as soon as it switches to page
  scroll, and an artifact whose content spills out of its boxes gets a frame
  tall enough to show all of it.
