### Fixed
- **The server-config editor shows the data-app credential windows.** `data_apps.credential_refresh_days`
  and `data_apps.credential_expiry_warning_days` were editable but missing from the section the
  editor and the overlay export return, so an admin could not see a value already set and the
  release regression could not compare them between instances.
