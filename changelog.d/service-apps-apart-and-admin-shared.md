### Changed
- **Service apps are listed apart and only an admin shares them.** An app that
  runs as a service account now carries a Service app mark with the account's
  name, and every app list leaves it out except its own
  [Service apps](/apps?view=service) view (`agnes app list --view service`,
  MCP `data_apps_list(view="service")`; `--view instance` still lists every
  app). Because everyone who opens a Service app sees what its account may
  see, adding a group or everyone to one is refused for anyone but an admin
  (`403 service_app_share_admin_only`) and an admin confirms it first; binding
  an app that is already shared to a service account asks for the same
  confirmation. Making the app private or removing a group still works for its
  owner. See [Running an app as a service account](/documentation/data-apps).
