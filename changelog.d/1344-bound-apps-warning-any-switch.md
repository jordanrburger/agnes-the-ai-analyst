### Fixed
- **A service account's Deactivate and Delete dialogs name its apps even while
  service accounts v2 is off.** An app can be bound to an account with only
  Service apps on, so the warning now reads the account's apps from
  `GET /api/data-apps?service_account=<id>` (admins only, every bound app),
  and it checks again each time a dialog opens.
