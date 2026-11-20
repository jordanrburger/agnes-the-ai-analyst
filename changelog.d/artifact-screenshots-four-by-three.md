### Fixed
- **Artifact screenshots fill their cards: sharp, full width, nothing cut off
  at the sides.** Agnes now photographs a page in a 1024x768 window, the 4:3
  shape of a card, and stores it as 1200x900 instead of shrinking it into a
  1200x630 frame with bars at the sides that the card then cropped. Cards get a
  720 px copy (`render.previews.sizes` now defaults to `[720, 480, 240]`), so
  they stay sharp on high-density screens. A link preview of a screenshot now
  shows the same 4:3 picture, with matching `og:image` size tags. Migration
  `0623_artifact_previews_4x3` re-takes every existing screenshot at the
  `render.previews.backfill_per_hour` pace; until a card's new one is ready it
  shows its page sheet. Space folder cards go back to titled sheets: a member's
  picture or the space's own screenshot was too small to read there, while an
  author's cover on the space still shows.
