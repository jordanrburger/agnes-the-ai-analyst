### Changed
- **The data-app builder skill now explains how an app handles its own roles.** A new reference says Agnes only passes the
  signed `X-Agnes-Viewer` header with the person, and the app maps that person to its own roles, checks them on the server
  and syncs roles from third-party systems itself.
