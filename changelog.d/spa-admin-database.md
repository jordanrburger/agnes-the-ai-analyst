### Internal
- Built a React `/admin/database` page (`DetailPage` archetype) alongside the
  existing Jinja one, composed from `@keboola/design` primitives and the
  shared `patterns/` archetypes; registered in `web/spa-routes.json` with
  `"spa": false` so the Jinja page keeps serving until the page is flipped.
