### Changed
- **Entra group changes reach SharePoint access within about 1–2 minutes (Membership Change Tracking, #4639).** In
  the `document` read model each SharePoint connection now keeps Microsoft Graph change notification subscriptions
  on `/groups` and `/users`. A notification starts the directory delta read at once instead of waiting for the
  5-minute read, which stays as the safety net. Agnes creates and renews the subscriptions by itself, deletes
  leftover ones of the same connection, and removes them when the `document` read model is switched off or the
  connection is deleted. They need the connection's webhook secret and a public HTTPS URL for the instance
  (`AGNES_BASE_URL` or `SERVER_URL`); without them a change still arrives within about 5.5 minutes. A directory
  notification never starts a content crawl. `access status` and the *Document permissions* panel list the
  subscriptions under `membership_change_tracking.subscriptions`. The `collection` read model is unchanged.
