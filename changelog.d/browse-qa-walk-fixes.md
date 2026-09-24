### Added
- **Marketplace listings show usage.** Every skill, plugin and agent-template
  card carries its 30-day numbers ("3 active · 42 calls · 7 installed", or
  "No usage yet"), and the Marketplace table view gains a Usage column — the
  same figures the detail page's telemetry chip shows, read in one bulk query
  per source per page.

### Fixed
- **Back links under named browse destinations return where you came from.**
  A Memory card's detail page no longer says "Back to library"; a Marketplace
  item's back link opens the trust tab that lists it (`/marketplace?tab=community`
  for a Community item, labelled "All community skills") instead of always
  landing on Verified; the Builder (`/skills`) goes back to Marketplace and
  lights its rail row; and `/library?section=skill|plugin|agent` keeps the band
  when it redirects to `/marketplace?section=…`.
- **"+ New agent" no longer leaves "Untitled" drafts behind** when the builder
  is abandoned through the rail, a reload or a closed tab — the unsaved
  placeholder is discarded on page leave, as "← All agents" already did. A
  failed create now shows the server's reason in a toast that stays on screen.
- **The collapsed rail names every row for screen readers.** The icon strip hid
  its labels with `visibility: hidden`, which also removed them from the
  accessibility tree and left every link unnamed; they are now hidden by
  opacity alone. The row for the current page carries `aria-current="page"`,
  and the setup launcher's accessible name matches its visible "Continue
  setup" title.
- **Activity center:** the leaderboard heading says when ties put more than ten
  people in the top 10; the daily chart's middle tick no longer repeats the
  maximum ("1, 1, 0"); detail-view links land on the record card and changing
  the period keeps your scroll position.
- **Marker.io hand-off hides Marker's own floating button**, and keeps it hidden
  after a capture closes, so "Report a problem" is the single entry point. The
  docs claimed `markerConfig.silent` did this; it only mutes Marker's console
  logging.
- **A brand mark (`instance.logo_mark_svg`) using `url(#id)` gradients or
  filters keeps its fill** on pages that render it twice (the chat hero and the
  collapsed rail): referenced ids are now suffixed per render site.
