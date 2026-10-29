### Internal
- The Jinja twins of `/admin/access`, `/admin/data-sources`, `/data-packages`
  and `/memory` are gone: their `/_legacy` routes, the dead Jinja handlers
  behind the React pages, the templates and the page-only scripts and
  stylesheets (`admin_access.js`, the group drawer, the table-policy
  component, the data-sources page scripts, `ds_page.css`). The four route
  records say `"legacy": false`; tests that pinned the Jinja markup are
  removed and the data-sources query budgets now measure
  `GET /api/admin/data-sources/overview`, the read the React page makes.
