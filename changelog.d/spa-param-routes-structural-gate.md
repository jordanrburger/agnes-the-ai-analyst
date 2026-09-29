### Internal
- SPA shell routes can now carry one `{name}` path parameter (`web/spa-routes.json`'s
  `entity` field + `app/web/spa.py`'s `ENTITIES` registry), with a matching seed and
  template path entry in the frontend gates' `pages.json` so a parameterized page
  gets a concrete, gated existence check and the same gate coverage as any other
  route.
- The frontend gates' blocking check for flipping a page to React is now
  **structural parity** (`web/gates/structure.spec.ts`: the page's text records
  and action inventory, order-insensitive, compared against its `/_legacy` Jinja
  twin) plus a Python role-parity check (`tests/test_spa_role_parity.py`: every
  legacy role and anonymous get an identical status code and redirect target from
  both twins) — replacing the pixel-diff comparison, which is now a review aid
  recorded as a PR annotation and in `output/gates/pixel-report.md` rather than a
  failing gate.
