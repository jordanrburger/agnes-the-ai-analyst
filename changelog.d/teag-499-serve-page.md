### Internal

- The web shell's catch-all now serves a page listed in `web/pages/` the way its own route does, through one `serve_page` path: public and session-only pages, server redirects, and the page's chrome and title. This prepares for retiring the per-route page handlers (TEAG-499).
