### Fixed
- **A hosted data app no longer receives the caller's Keboola Storage token.** On
  instances that accept the `X-StorageApi-Token` header for sign-in, the data-app
  proxy now strips it before the request reaches the app's container, the same
  way it already strips `Authorization` and `Cookie`.
- **A hosted data app can reach the internet only on ports 443 and 80.** The
  data-app egress proxy refused nothing by port, so app code could tunnel through
  `CONNECT` to any public port, such as a database or a mail server, although the
  documentation said only HTTP and HTTPS leave. Calls, dependency installs and
  git fetches over HTTPS on port 443 are unchanged; HTTPS to another port, such
  as 8443, is now refused. An app whose container was created before hosted apps
  moved to their internal network keeps its earlier reach until the app is
  redeployed.
