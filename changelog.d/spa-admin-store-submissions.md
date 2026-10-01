### Internal
- Built a React `IndexPage` implementation of the `/admin/store/submissions`
  list (facet filters for status/type, name/version search, sortable columns,
  pagination) alongside the existing Jinja page. Not yet served — the
  `web/spa-routes.json` entry stays `spa: false` and the Jinja template keeps
  answering production traffic; the detail page
  (`/admin/store/submissions/{id}`) stays Jinja-only regardless.
