### Fixed
- **Chat page timings recorded just before you leave the page reach the server.** The web
  journey metrics an admin reads were losing every sample flushed as the tab closed or navigated
  away, because the browser cancelled that request.
