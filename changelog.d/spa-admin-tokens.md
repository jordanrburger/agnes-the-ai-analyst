### Internal
- Built a React `/admin/tokens` page (`web/src/routes/admin/tokens.tsx`,
  `web/src/features/tokens/`) on the `IndexPage` archetype, alongside the
  Jinja page it has not replaced yet (`web/spa-routes.json` keeps the route
  `spa: false`, so `app/web/templates/admin_tokens.html` keeps serving
  production). That template's inline `<style>` moved to
  `app/web/static/css/admin_tokens.css`, shared by both renders.
