### Fixed
- **A sleeping data app can be woken by an MCP client or a script, not only by
  a browser.** A woken app used to stay "deploying" until a browser's
  "starting" page checked on it. So an MCP source pointing at a data app, for
  example a tool Grok calls through the edge, answered 503 on every call. A
  request to a waking app now asks the runner whether the app is ready, at
  most once every five seconds per app, and is served as soon as it is.
  Requests that arrive while the app is still starting keep getting 503
  `{"status": "waking"}`.
