### Changed
- **Service apps are marked, and only an admin shares them.** An app that runs
  as a service account stays a hosted app and now carries a second **Service
  app** mark with the account's name; on the Apps page a **Service apps** view
  lists only them and **Filter → Type** shows or hides them, and
  `agnes app list` shows it as `hosted (service app)`. Because everyone who opens a Service app sees what
  its account may see, adding a group or everyone to one is refused for anyone
  but an admin (`403 service_app_share_admin_only`) and an admin confirms it
  first; binding an app that is already shared to a service account asks for
  the same confirmation, and the admin grants API sends a Service app to the
  sharing API (`422 use_service_app_sharing`). Making the app private or
  removing a group still works for its owner. See
  [Running an app as a service account](/documentation/data-apps).
