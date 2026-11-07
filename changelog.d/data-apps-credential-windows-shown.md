### Fixed
- **`GET /api/admin/server-config` returns the data-app credential windows.** The section endpoint
  and its overlay export left out `data_apps.credential_refresh_days` and
  `data_apps.credential_expiry_warning_days`, although both are editable, so the release
  regression could not compare them between instances.
