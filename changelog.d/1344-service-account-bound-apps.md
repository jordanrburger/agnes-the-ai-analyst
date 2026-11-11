### Added
- **A service account's page lists the apps that run as it, and its Deactivate
  and Delete dialogs name them.** On `/admin/service-accounts/{id}`, **Apps
  running as this account** links each app to its page. Deactivating or
  deleting the account (from its page, from People or from its person page)
  first shows which apps lose their access, so an admin cleaning up accounts
  does not stop an app such as a Power BI sync without knowing.
