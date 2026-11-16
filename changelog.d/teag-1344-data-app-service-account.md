### Added
- **An admin can run a hosted app as a service account, behind the
  `data_app_service_identity` switch (off by default).** On the app's page,
  with `agnes app set-identity <slug> service_account:<account>` or through
  MCP, an admin binds the app to a service account: the app's token and its
  git credential then belong to the account, so the app reads with the
  account's grants and keeps working when its owner leaves. Only an admin
  binds an app or moves it back to its owner or to each viewer; binding
  revokes the tokens the app held before, and deactivating the account
  revokes the tokens of every app bound to it. `agnes admin service-account
  show` and `agnes app show` print the binding. See
  `/documentation/service-accounts`.
