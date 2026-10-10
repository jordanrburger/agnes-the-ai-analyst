### Changed
- The primary button on every list page (New package, New token, New rule and the like) moved from the search row to the top right of the page header, where detail pages already keep theirs. The search row keeps search, filters and display options only.
- Artifacts now uses the shared list toolbar: view tabs with other places on the right, one Filter menu, one Display menu, and New artifact (or New design system) in the page header. Saved views, the changed-view dot, display preferences and the URL state behave as before.

### Internal
- New `ViewTabs` and `DisplayMenu` patterns, and `IndexPage` slots for a views row, a Filter menu with chips and an "N of M" count, and a Display menu. A ratchet test freezes the legacy `filter` slot and `ExclusiveFacetFilter` users so new lists compose from the shared toolbar.
