### Fixed
- **Scrolling an artifact on a phone answers the first swipe.** When the whole
  page scrolls, the artifact's frame no longer keeps a few pixels of its own
  scroll, so a swipe at the very top or bottom moves the page instead of doing
  nothing. The page also becomes scrollable as soon as it switches to page
  scroll. The frame grows to show content that spills out of its boxes,
  including a section opened later, and an artifact whose height can't be
  measured reliably keeps scrolling inside its frame, so no content is cut off.
