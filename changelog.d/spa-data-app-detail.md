### Internal
- Built a React port of `/apps/detail/{slug}` (`web/src/routes/apps/detail.$slug.tsx`),
  composed from the `DetailPage` archetype, matching the existing Jinja
  page's owner, state, sharing, deployed SHA and data-package fields, plus
  the Deploy/Stop controls, logs panel, data-identity save and handoff-prompt
  copy action. Its `web/spa-routes.json` entry stays `spa: false`, so the
  Jinja page keeps serving production; a `/_legacy/apps/detail/{slug}`
  mirror carries the pre-flip parity target. The React route shows the
  sharing fact as a read-only badge rather than the Jinja page's interactive
  chip-and-dialog control, pending a reusable interactive-badge pattern
  (tracked for issue #3131).
