### Internal
- Built a React `DetailPage` implementation of the
  `/semantic-layer/{slug}/{object_id}` semantic-layer object page
  (`web/src/routes/semantic-layer/$slug/$.tsx`,
  `web/src/features/semantic-object-detail/`), alongside the Jinja page it
  has not replaced yet — `web/spa-routes.json` keeps the route `spa: false`,
  so `app/web/templates/semantic_layer_object.html` keeps serving production
  traffic. Fixed `matchesTemplate`'s trailing-splat matching
  (`web/src/routePattern.ts`) along the way, needed for this repo's first
  `$`-splat route to ever be recognized as served once flipped.
  The SPA shell router now serves a trailing-`/$` route as a `:path`
  parameter, with an entity lookup that checks the whole path
  (`EntityLookup.splat_exists`), so a forced or flipped object page answers
  the Jinja twin's 404 for a missing or unreadable object.
