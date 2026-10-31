### Fixed
- **A page that doesn't exist now reads "This page doesn’t exist" everywhere**,
  with the same explanation and Go home / Back actions, whether the server or
  client navigation answers it. Client navigation said "Page not found" before.
- **With client navigation on, an error page's browser tab says "Error 404" or
  "Error 403"**, as the server intends. It used to keep the previous page's
  title, or the route's title on a reload. Going back to the page restores its
  title.
