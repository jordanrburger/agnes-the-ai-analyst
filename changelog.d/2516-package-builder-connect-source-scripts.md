### Fixed
- **The data-package builder's "Connect a source" wizard no longer fails to
  initialize.** `data_sources_page.js` and `data_sources_sharepoint_wizard.js`
  threw a `TypeError` at load on `/admin/data-packages/new` and `/edit`
  because a handful of their top-level DOM lookups target elements that only
  exist on `/admin/data-sources` (its connections list, and the dedicated
  SharePoint sub-wizard). Those lookups are now guarded so both scripts
  finish initializing wherever they're loaded.
