### Internal
- Built the React twin of the catalog data-package detail page (`/catalog/p/{slug}`),
  kept off (`spa: false`) until its flip; the Jinja page is unchanged and keeps
  serving the route.

### Fixed
- A coming-soon data package no longer offers "Download locally" on its
  catalog page: it is not delivered yet, so the download reported success
  while no local copy ever arrived. The package detail API now reports
  `deliverable`.
