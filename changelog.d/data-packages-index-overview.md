### Added
- **`GET /api/admin/data-packages/overview`** returns the admin inventory of
  every Data Package and Memory Domain — table and item counts, source types,
  categories, the groups each is shared with and at which tier — plus the
  distributable tables no package carries. Admin only. The `/admin/data-packages`
  page now renders from the same computation, so the two cannot disagree.

### Internal
- The `/admin/data-packages` page's styles moved from an inline `<style>` block
  to `css/admin_data_packages.css`, and a `web/` feature module
  (`features/data-packages-index`) holds the typed client, columns and facets the
  React twin of the page will render with.
