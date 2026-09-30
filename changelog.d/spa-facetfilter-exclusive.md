### Internal
- Added an exclusive, always-selected mode to the SPA `FacetFilter` pattern
  (`ExclusiveFacetFilter` — single-choice status tabs, cannot be cleared,
  ARIA APG automatic-activation Tabs semantics) and built `/admin/studio/
  suggestions` as its pilot, composed entirely from existing archetypes plus
  the new mode. The route ships `spa: false`: it is built and tested but not
  served — the legacy Jinja page keeps answering `/admin/studio/suggestions`
  until a follow-up flips it. Its `/_legacy` parity mirror now redirects with
  an explicit 302 (was the framework's 307 default) when Studio is disabled,
  matching the SPA shell guard's own redirect.
- The SPA `IndexPage` pattern gained a `filter` toolbar slot and an optional
  table/cards view switch (the design system's icon toggle; a fluid card
  grid, remembered per viewer). Its primary action now sits right-aligned in
  the toolbar, as on the legacy pages, which also moves it on the live `/admin/mcp-sources` and
  `/admin/knowledge-digests` SPA pages.
