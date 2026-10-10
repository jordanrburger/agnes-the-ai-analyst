### Changed
- On single-list pages (knowledge digests, semantic sources, marketplaces, MCP sources, design systems, my issues), the primary button moved from the search row to the top right of the page header, where detail pages already keep theirs. Other pages made of several sections keep their buttons in the section heads for now.
- Artifacts now uses the shared list toolbar: view tabs with other places on the right, one Filter menu, one Display menu, and New artifact (or New design system) in the page header. Saved views, the changed-view dot, display preferences and the URL state behave as before.
- Data packages now has one search and one Filter menu for both Data Packages and Memory Domains (a category only some lists have narrows only those, and its chip names them), each section heading shows its own count, and the create buttons became a single New menu (New package, New memory domain) with Suggest packages by bucket beside it.

### Internal
- New `ViewTabs` and `DisplayMenu` patterns, and `IndexPage` slots for a views row, a Filter menu with chips and an "N of M" count, and a Display menu. A ratchet test freezes the legacy `filter` slot and `ExclusiveFacetFilter` users so new lists compose from the shared toolbar.
