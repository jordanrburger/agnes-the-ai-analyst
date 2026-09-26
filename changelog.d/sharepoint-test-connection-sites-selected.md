### Fixed
- **SharePoint "Test connection" no longer fails for a `Sites.Selected` app
  registration.** Graph refuses every site listing for that permission, and the
  test read the 403 as a broken connection even though the certificate and
  token had already authenticated. It now reports the connection as
  authenticated and checks every site it knows by id: sites added by URL and
  saved site scopes. A saved site with no grant is a warning that names it;
  throttling, an outage or a token failure still fails the test. Listing a named
  site's drives now answers a 403 with `sharepoint_site_not_granted` instead of
  the generic `sharepoint_graph_error` (#2952).
