### Fixed
- **Back links under named browse destinations return where you came from.**
  A Memory card's detail page no longer says "Back to library" (its card
  linked with `?source=library`); a Marketplace item's back link opens the
  trust tab that lists it (`/marketplace?tab=community` for a Community item,
  labelled "All community skills") instead of always landing on Verified; the
  Builder (`/skills`) goes back to Marketplace and lights its rail row; and
  `/library?section=skill|plugin|agent` keeps the band when it redirects to
  `/marketplace?section=…`.
