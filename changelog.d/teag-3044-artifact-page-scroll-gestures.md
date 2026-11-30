### Fixed
- **Scrolling an artifact on a phone answers the first swipe.** When the whole
  page scrolls, the artifact's frame no longer keeps a few pixels of its own
  scroll, so a swipe at the very top or bottom moves the page instead of doing
  nothing. The page also becomes scrollable as soon as it switches to page
  scroll. Only simple layouts scroll with the page: an artifact with a set
  height on its page, percentage heights, a box that clips or scrolls its own
  content, collapsible sections or dialogs keeps scrolling inside its frame, so
  no content is cut off.
