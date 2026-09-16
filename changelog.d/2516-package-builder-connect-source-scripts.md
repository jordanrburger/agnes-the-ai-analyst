### Fixed
- **The data-package builder's Add-data wizard no longer throws.**
  `data_sources_page.js` and `data_sources_sharepoint_wizard.js` are shared
  with `/admin/data-sources`, but a handful of their DOM lookups — at load,
  on every Escape press, and in the SharePoint picker tile — target elements
  (the connections list, its load-connections call, the dedicated SharePoint
  sub-wizard) that only exist on that page. Those lookups are now guarded,
  and the SharePoint tile disables itself where its own drawer isn't
  rendered, instead of opening a wizard it cannot initialize.
