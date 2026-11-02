### Added

- **Admins can see how often each app is opened on the Telemetry page.** With the new `app_opens_telemetry` switch on (off by default, in Server config), an Apps section on `/admin/telemetry` shows opens, different people and last opened per app for the window chosen at the top of the page. `GET /api/admin/data-apps/usage`, `agnes admin apps usage --days N` and the MCP tool `admin_data_apps_usage` take an optional `days`, and the counts follow the `open_counts` switch as before.
