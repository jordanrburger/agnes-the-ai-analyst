### Fixed
- **Cloning a SharePoint connection no longer copies its Graph change-notification
  subscriptions.** The clone starts with no scopes, so it treated every copied
  subscription as belonging to a drive that had left scope, and its first
  `subscriptions/ensure` or nightly renewal deleted those subscriptions in
  Graph. The source connection then stopped receiving change notifications
  without any error.
