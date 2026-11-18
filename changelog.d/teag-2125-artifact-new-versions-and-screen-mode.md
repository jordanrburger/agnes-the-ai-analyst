### Added
- **An open artifact now says when a newer version is published.** The
  artifact viewer and the reader link both check about every 30 seconds while
  the page is visible and show "vN has been published · Show it"; they never
  switch on their own while you read. Open the link with `?refresh=auto`
  (*Copy link for a screen* in the viewer's *More links*) to show an artifact
  on a wall screen or a TV: it switches to each new version by itself and
  reloads its live data at the artifact's refresh interval, within the
  author's refresh limits. Works for public and password links and for
  signed-in readers, and never shows more than a reload would. See
  [Artifacts](/documentation/artifacts#show-an-artifact-on-a-screen).
