### Changed

- **Admins can see who opens each app over a chosen period.** The Apps page (`/admin/apps`) has a period switch (7, 30, 90 days or all time) and shows opens, different people and last opened per app for that period; you can sort by most opens, most people or recently opened. `GET /api/admin/data-apps/usage`, `agnes admin apps usage --days N` and the MCP tool `admin_data_apps_usage` take an optional `days`, and the counts follow the `open_counts` switch as before.
- **Apps moved to the Activity section of the admin menu.** The page sits after Adoption instead of under Content, and its period switch looks like the one on the Audit log.
