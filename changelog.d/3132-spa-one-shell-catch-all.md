### Changed
- With client-side navigation on (`instance.client_navigation`), moving between
  sections — including between app and admin pages — no longer reloads the
  page: one shell serves app and admin pages and React switches the layout,
  title and stylesheets. Only pages still served by the server and the
  sign-in pages load a new document.
- With client-side navigation on, an address no page claims shows the
  "Page not found" state inside the app (status 404), and a signed-out reader
  is sent to sign in first. After a deploy, a page whose code chunk has gone
  stale reloads once instead of failing.
